# CaaP report: pick_place_bowl

generated 2026-12-02T12:31:11+01:00 · run `results/simulation/other-task-example/claude`

Task: Pick up the cube and put it in the bowl.

## Result

| metric | value |
| --- | --- |
| Policy | `runs/20261202-121932-pick_place_bowl/policy_final.py` |
| Simulation | 10/10 |
| Real arm | - |
| Time per episode (median, motion only) | 18.4 s |
| First correct version | 17.0 s |
| Physical floor at vmax | - |
| LLM calls at run time | 0 |
| Cost per episode at run time | $0 |

## One-time synthesis cost

| metric | value |
| --- | --- |
| Wall-clock | 1.5 min |
| Iterations (versions written) | 2 |
| Simulation batches | 2 |
| Real trials | 0 |
| LLM calls | 2 |
| Tokens in / out | 10.4k / 6.3k |
| Dollars | $0.083 |

### Versions

| version | phase | sim | real | median | refusals | $ | what changed | kept |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1 | correctness | 9/10 | - | 17.0 s | too_fast @ step 0 ×32, joint_limit @ step 0 ×2 | $0.038 | First version, no feedback yet. The plan is look, detect, refine, open the gripper wide, descend onto the cube at its detected yaw, close, lift, carry to the bowl, release, go home, then verify with cube_in_bowl().; Every motion goes through a go() helper that calls plan() and retries a too_fast refusal with 1.4x the time. If it is still refused, it falls back to move_to on the last waypoint. The retry limit is 2.; Grasp check: is_holding() after closing. If it fails, the policy opens the gripper, lifts, re-looks and retries once. That covers the ~5 mm detection error.; All heights, times, offsets and grip settings are in PARAMS, and x_off / y_off default to 0, so they can be tuned later.; The cube is carried at a 0.11 m tip height, which clears the 4 cm walls. It is released over the bowl centre and the arm goes home with the gripper open. | yes |
| v2 | correctness | 10/10 | - | 18.4 s | too_fast @ step 0 ×11 | $0.045 | Seed 3 failed with joint_limit@0 x2 on the lift. The cube was at x=0.159, close to the base, and a 0.11 m tip height there is out of reach. The lift now goes to lift_z=0.08, the same height as the hover, which already planned fine at that spot. The climb to carry_z happens on the transport leg towar; go() now repairs a joint_limit refusal by lowering every waypoint z by z_step (floored at z_min). too_fast still gets 1.4x time. Together they stay within the 2-repair limit.; too_fast@0 was refused 32 times, and the approach took 3.56 s against 1.5 s requested. I raised the default times for approach, descend and transport so the first plan is accepted.; Pick retry, status checks and the final cube_in_bowl() check are unchanged. 9/10 seeds already succeeded. | yes |

## Models

| key | id | provider | weights | role | $ in / 1M | $ out / 1M |
| --- | --- | --- | --- | --- | --- | --- |
| claude_sonnet | claude-sonnet-5-5 | anthropic | closed | coder | $2.00 | $10.00 |

## Assets

- Run directory: `results/simulation/other-task-example/claude`
- Events: `results/simulation/other-task-example/claude/events.jsonl`

## Notes

- no live-agent baseline found: comparison A is omitted (run `caap baseline agent`)
- Seconds are medians over successful episodes; tokens and dollars per episode are means over every attempt.
- Break-even = synthesis cost / (agent cost per episode - policy cost per episode), rounded up to a whole episode, undefined when the policy saves nothing.
- Projections reuse the agent's measured token counts at list prices from config/models.yaml and are not measurements.
