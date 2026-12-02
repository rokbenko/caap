# CaaP report: pick_place_bowl

generated 2026-12-02T12:31:14+01:00 · run `results/simulation/other-task-example/nemotron-off-1`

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
| Wall-clock | 2.8 min |
| Iterations (versions written) | 12 |
| Simulation batches | 12 |
| Real trials | 0 |
| LLM calls | 11 |
| Tokens in / out | 42.5k / 7.9k |
| Dollars | $0.02 |

### Versions

| version | phase | sim | real | median | refusals | $ | what changed | kept |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, too_fast @ step 1 ×20 | $0.002 | look() to find the cube, then refine_cube() for a precise grasp target; approach above the cube, descend to grasp height, close the gripper; lift the cube, move to the bowl centre, release the cube; return to HOME and verify the cube is in the bowl with cube_in_bowl(); plan each motion, repair refusals once by adding time, then fall back to move_to | yes |
| v2 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, too_fast @ step 1 ×20 | $0.002 | Increased all movement durations to avoid too_fast refusals; Kept the same reliable sequence: detect, approach, grasp, lift, transport, release, home; Added a single repair pass that scales times by 1.5x if a plan is refused | yes |
| v3 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, too_fast @ step 1 ×20 | $0.003 | Increased durations further (4-5s per move) to eliminate too_fast refusals; Kept the same reliable sequence: detect, approach, grasp, lift, transport, release, home; Added a single repair pass that scales times by 1.5x if a plan is refused | yes |
| v4 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, too_fast @ step 1 ×20 | $0.003 | Increased durations to 6-8s per move to eliminate too_fast refusals; Kept the same reliable sequence: detect, approach, grasp, lift, transport, release, home; Added a single repair pass that scales times by 1.5x if a plan is refused | yes |
| v5 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, too_fast @ step 1 ×20 | $0.003 | Increased durations to 12-15s per move to eliminate too_fast refusals; Kept the same reliable sequence: detect, approach, grasp, lift, transport, release, home; Added a single repair pass that scales times by 1.5x if a plan is refused | yes |
| v6 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, too_fast @ step 1 ×20 | $0.003 | Increased durations to 20-25s per move to eliminate too_fast refusals; Kept the same reliable sequence: detect, approach, grasp, lift, transport, release, home; Added a single repair pass that scales times by 1.5x if a plan is refused | yes |
| v7 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, too_fast @ step 1 ×20 | $0.003 | Increased durations to 40-50s per move to eliminate too_fast refusals; Kept the same reliable sequence: detect, approach, grasp, lift, transport, release, home; Added a single repair pass that scales times by 1.5x if a plan is refused | yes |
| v8 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, too_fast @ step 1 ×10 | $0.003 | Increased durations to 100-120s per move to eliminate too_fast refusals; Kept the same reliable sequence: detect, approach, grasp, lift, transport, release, home; Added a single repair pass that scales times by 1.5x if a plan is refused | yes |
| v9 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, too_fast @ step 1 ×20 | $0 | start from the seed policy | yes |
| v10 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, too_fast @ step 1 ×20 | $0.0003 | PARAMS edit 1 | yes |
| v11 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, too_fast @ step 1 ×20 | $0.0003 | PARAMS edit 2 | yes |
| v12 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, too_fast @ step 1 ×20 | $0.0003 | PARAMS edit 3 | yes |

## Models

| key | id | provider | weights | role | $ in / 1M | $ out / 1M |
| --- | --- | --- | --- | --- | --- | --- |
| nemotron_super_vl_nebius:none | nemotron_super_vl_nebius:none |  | closed | coder | - | - |

## Assets

- Run directory: `results/simulation/other-task-example/nemotron-off-1`
- Events: `results/simulation/other-task-example/nemotron-off-1/events.jsonl`

## Notes

- no live-agent baseline found: comparison A is omitted (run `caap baseline agent`)
- Seconds are medians over successful episodes; tokens and dollars per episode are means over every attempt.
- Break-even = synthesis cost / (agent cost per episode - policy cost per episode), rounded up to a whole episode, undefined when the policy saves nothing.
- Projections reuse the agent's measured token counts at list prices from config/models.yaml and are not measurements.
