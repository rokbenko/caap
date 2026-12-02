# CaaP report: pick_place_bowl

generated 2026-12-02T12:27:28+01:00 · run `results/simulation/nemotron-reasoning-off/20261202-120222-pick_place_bowl`

Task: Pick up the cube and put it in the bowl.

## Result

| metric | value |
| --- | --- |
| Policy | `runs/20261202-120222-pick_place_bowl/policy_final.py` |
| Simulation | 9/10 |
| Real arm | - |
| Time per episode (median, motion only) | 13.2 s |
| First correct version | 15.4 s |
| Physical floor at vmax | - |
| LLM calls at run time | 0 |
| Cost per episode at run time | $0 |

## One-time synthesis cost

| metric | value |
| --- | --- |
| Wall-clock | 1.8 min |
| Iterations (versions written) | 8 |
| Simulation batches | 8 |
| Real trials | 0 |
| LLM calls | 8 |
| Tokens in / out | 39.0k / 6.3k |
| Dollars | $0.017 |

### Versions

| version | phase | sim | real | median | refusals | $ | what changed | kept |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1 | correctness | 0/10 | - | - | too_fast @ step 0 ×14, joint_limit @ step 0 ×9 | $0.002 | look() then detect_cube() to locate the cube from the taught camera pose; refine_cube() for a better grasp estimate, then descend with jaws open at the cube yaw; close the gripper, verify with is_holding(), then lift straight up; transport to the bowl centre at lift height, open the gripper to release; go_home() and confirm with cube_in_bowl(); return "done" only on success | yes |
| v2 | correctness | 9/10 | - | 15.4 s | too_fast @ step 0 ×15 | $0.002 | Reduced lift_z from 0.15 to 0.10 m to stay within joint limits while clearing the cube; Increased all segment durations to avoid too_fast refusals (approach 2.0 s, descend 1.5 s, lift 1.5 s, transport 2.0 s); Kept the same detect → approach → grasp → lift → transport → release → home sequence | yes |
| v3 | correctness | 9/10 | - | 15.9 s | too_fast @ step 0 ×15 | $0.002 | Increased t_descend from 1.5 to 2.0 s to eliminate too_fast refusals on the grasp descent; Kept lift_z at 0.10 m to stay within joint limits; Kept all other durations generous to avoid too_fast refusals | yes |
| v4 | correctness | 9/10 | - | 16.9 s | too_fast @ step 0 ×15 | $0.002 | Increased t_descend from 2.0 to 3.0 s to eliminate too_fast refusals on the grasp descent; Kept lift_z at 0.10 m to stay within joint limits; Kept all other durations generous to avoid too_fast refusals | yes |
| v5 | speed | 0/10 | - | - | too_fast @ step 0 ×24 | $0.002 | Merged approach and descend into one waypoint (hover→grasp) to save time; Merged lift and transport into one waypoint (lift→bowl) to save time; Reduced all t_arrive values to the minimum that avoids too_fast refusals; Lowered hover_z to 0.04 m to shorten travel distance; Open gripper during final descent over the bowl (grip=0 at bowl waypoint) | no |
| v6 | speed | 9/10 | - | 13.8 s | too_fast @ step 0 ×28 | $0.002 | Reduced t_approach from 2.0 to 1.5 s; Reduced t_descend from 1.5 to 1.0 s; Reduced t_lift from 1.5 to 1.0 s; Reduced t_transport from 2.0 to 1.5 s; Kept the same waypoint structure as the accepted base policy | yes |
| v7 | speed | 0/10 | - | - | too_fast @ step 0 ×24 | $0.002 | Merged approach and descend into one waypoint (hover→grasp) to save time; Merged lift and transport into one waypoint (lift→bowl) to save time; Reduced all t_arrive values to the minimum that avoids too_fast refusals; Lowered hover_z to 0.04 m to shorten travel distance; Open gripper during final descent over the bowl (grip=0 at bowl waypoint) | no |
| v8 | speed | 9/10 | - | 13.2 s | too_fast @ step 0 ×39 | $0.002 | Reduced t_approach from 1.5 to 1.2 s; Reduced t_descend from 1.0 to 0.8 s; Reduced t_lift from 1.0 to 0.8 s; Reduced t_transport from 1.5 to 1.2 s | yes |

## A. Live agent vs frozen policy

|  | Live agent (nemotron_super_vl_nebius:none) | CaaP policy | Delta |
| --- | --- | --- | --- |
| Seconds per successful episode (median) | - | 13.2 s | - |
| of which LLM s / motion s | - / - | 0 / 13.2 |  |
| LLM calls per episode | 10 | 0 |  |
| Tokens per episode (in / out) | 23.1k / 1.6k | 0 / 0 |  |
| Cost per episode | $0.008 | $0 |  |
| Success (sim) | 0/10 | sim 9/10 |  |
| One-time synthesis | n/a | 1.8 min, 8 iterations, $0.017 |  |
| Cost per 1,000 episodes | $8.37 | $0.017 (synthesis only) |  |

Break-even: not defined on time, 3 episodes on cost (synthesis repaid).

- **Projection:** same token counts at Claude Sonnet 5.5 list price (projection): $0.062 per episode, $62.15 per 1,000 episodes.

## Models

| key | id | provider | weights | role | $ in / 1M | $ out / 1M |
| --- | --- | --- | --- | --- | --- | --- |
| nemotron_super_vl_nebius:none | nemotron_super_vl_nebius:none |  | closed | coder, agent | - | - |

## Assets

- Run directory: `results/simulation/nemotron-reasoning-off/20261202-120222-pick_place_bowl`
- Events: `results/simulation/nemotron-reasoning-off/20261202-120222-pick_place_bowl/events.jsonl`

## Notes

- agent baseline episodes read from results/simulation/nemotron-reasoning-off/20261202-120648-agent
- the live agent had no successful episode: speed-up and break-even are undefined
- Seconds are medians over successful episodes; tokens and dollars per episode are means over every attempt.
- Break-even = synthesis cost / (agent cost per episode - policy cost per episode), rounded up to a whole episode, undefined when the policy saves nothing.
- Projections reuse the agent's measured token counts at list prices from config/models.yaml and are not measurements.
