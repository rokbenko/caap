# CaaP report: pick_place_bowl

generated 2026-12-02T12:30:35+01:00 · run `results/simulation/nemotron-default-reasoning/20261202-115149-pick_place_bowl`

Task: Pick up the cube and put it in the bowl.

## Result

| metric | value |
| --- | --- |
| Policy | `runs/20261202-115149-pick_place_bowl/policy_final.py` |
| Simulation | 9/10 |
| Real arm | - |
| Time per episode (median, motion only) | 17.6 s |
| First correct version | 17.6 s |
| Physical floor at vmax | - |
| LLM calls at run time | 0 |
| Cost per episode at run time | $0 |

## One-time synthesis cost

| metric | value |
| --- | --- |
| Wall-clock | 10.7 min |
| Iterations (versions written) | 14 |
| Simulation batches | 14 |
| Real trials | 0 |
| LLM calls | 13 |
| Tokens in / out | 69.9k / 92.0k |
| Dollars | $0.104 |

### Versions

| version | phase | sim | real | median | refusals | $ | what changed | kept |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1 | correctness | 0/10 | - | - | too_fast @ step 0 ×19, joint_limit @ step 0 ×27 | $0.011 | Plan: look() → detect_cube() → refine_cube() to get the grasp pose, then execute approach, grasp, lift, transport, release, and home segments.; Use s.plan() with up to two slow-down retries on refusal; fall back to "failed" if it still refuses.; Check s.status() after each motion and call s.recover() at most once on error.; Grasp at the refine_cube() result with x_off / y_off corrections from PARAMS (default 0.0).; End at HOME with the gripper open and verify with s.cube_in_bowl(). | yes |
| v2 | correctness | 3/10 | - | 17.3 s | too_fast @ step 0 ×26, joint_limit @ step 0 ×3 | $0.01 | Normalize cube yaw to [-45, 45] degrees to minimize wrist roll and avoid joint-limit refusals.; Smarter plan repair: on too_fast increase step time; on joint_limit/unreachable raise z slightly and/or rotate yaw by 90° (cube is symmetric).; Slightly higher grasp_z (0.025) and lower lift_z (0.12) to stay clear of joint limits while grasping and lifting.; Keep the same segment structure: detect → approach → grasp → lift → transport → release → home. | yes |
| v3 | correctness | 7/10 | - | 18.3 s | too_fast @ step 0 ×24, joint_limit @ step 0 ×6 | $0.011 | Increased all move durations to reduce too_fast refusals.; Lowered grasp_z to 0.015 m so the jaws engage the cube’s sides rather than passing over it.; Added an explicit s.open_gripper() before the approach to guarantee the jaws are fully open.; Kept yaw normalization to [-45, 45] to avoid wrist joint limits.; Simplified release: descend to release_z, open, then go home (removed the extra lift). | yes |
| v4 | correctness | 7/10 | - | 20.0 s | too_fast @ step 0 ×21, joint_limit @ step 0 ×6 | $0.011 | Lowered grasp_z to 0.01 m so the jaws engage the cube’s sides instead of passing over it.; Increased all move durations to reduce too_fast refusals.; Lift now uses yaw = 0° (neutral wrist) instead of the grasp yaw to avoid wrist joint limits at the workspace edge.; Kept joint_limit repair: raise z slightly and rotate yaw by 90° (cube is symmetric). | yes |
| v5 | correctness | 7/10 | - | 19.1 s | too_fast @ step 0 ×16, joint_limit @ step 0 ×6 | $0.008 | Raised grasp_z to 0.02 m so the jaws close on the cube’s sides instead of passing under it.; Kept the grasp yaw through lift and transport to avoid wrist roll near the workspace edge (the main cause of joint_limit on lift).; Increased all move durations further to cut down too_fast refusals.; joint_limit repair now raises z and resets yaw to neutral (0°) rather than rolling the wrist by 90°. | yes |
| v6 | correctness | 7/10 | - | 20.1 s | too_fast @ step 0 ×9, too_fast @ step 1 ×7, joint_limit @ step 1 ×6 | $0.01 | Split lift into a small clearance move at grasp yaw, then a reoriented lift to carry height at neutral yaw to avoid wrist joint limits.; Lowered grasp_z to 0.015 m to better engage the cube sides.; Increased move durations to reduce too_fast refusals.; joint_limit repair now raises z more aggressively and resets yaw to neutral. | yes |
| v7 | correctness | 7/10 | - | 21.7 s | too_fast @ step 0 ×9, joint_limit @ step 0 ×6 | $0.006 | Removed the mid-air yaw reorientation during lift; the arm now keeps the grasp yaw from approach through release to avoid joint_limit on the lift waypoint.; Lowered grasp_z to 0.01 m so the jaws close lower on the cube sides and reduce “closed on nothing” failures.; Increased all move durations further to suppress too_fast refusals.; Kept the joint_limit repair that raises z and resets yaw to neutral as a fallback. | yes |
| v8 | correctness | 7/10 | - | 21.1 s | too_fast @ step 0 ×9, too_fast @ step 1 ×7, joint_limit @ step 1 ×6 | $0.009 | Removed the redundant approach waypoint since refine_cube() already leaves the arm at the hover pose; descend directly to grasp to eliminate too_fast@0 on approach.; Raised grasp_z to 0.02 m so the jaws close on the cube sides rather than passing under it, fixing “closed on nothing”.; Split lift into two waypoints (clear then full height) at the same grasp yaw to give the arm a gentler path and reduce joint_limit on the lift.; Increased all move durations further to suppress too_fast refusals. | yes |
| v9 | correctness | 7/10 | - | 18.3 s | too_fast @ step 0 ×24, joint_limit @ step 0 ×6 | $0 | start from the seed policy | yes |
| v10 | correctness | 9/10 | - | 17.6 s | too_fast @ step 0 ×23 | $0.005 | PARAMS edit 1 | yes |
| v11 | speed | 9/10 | - | 15.4 s | too_fast @ step 0 ×14, too_fast @ step 1 ×10 | $0.008 | Merged lift and transport into one plan() call with two waypoints, removing a full plan/execute round-trip and saving roughly one second.; Dropped the separate approach segment; the arm descends directly from the refine_cube hover pose to grasp_z, eliminating the approach waypoint and its too_fast refusals.; Lowered lift_z to 0.08 m and release_z to 0.02 m to shorten vertical travel while keeping safe clearance.; Open the gripper during the final descent by setting grip=0 on the release waypoint, removing a separate open_gripper() dwell before home.; Shortened all move durations and used a 1.6× repair multiplier on too_fast refusals to stay close to the speed floor without triggering refusals. | no |
| v12 | speed | 9/10 | - | 16.1 s | too_fast @ step 0 ×33 | $0.004 | Kept all segments separate (detect, approach, grasp, lift, transport, release, home) for reliability instead of merging lift and transport.; Used grip=0 on the release waypoint so the gripper opens while descending to the bowl, saving a separate open_gripper() call.; Added normalize_yaw() to keep wrist yaw within ±45° and avoid joint_limit refusals.; Set t_descend to 1.5 s and t_lift to 1.0 s for safer, more reliable motion profiles.; Open the gripper in the approach segment before descending to grasp. | no |
| v13 | speed | 7/10 | - | 16.1 s | too_fast @ step 0 ×29, joint_limit @ step 0 ×6 | $0.004 | Added normalize_yaw() to keep wrist yaw within ±45° and avoid joint_limit refusals.; Kept all segments separate (detect, approach, grasp, lift, transport, release, home) for reliability.; Used grip=0 on the release waypoint so the gripper opens while descending to the bowl.; Added is_holding() check after close_gripper() to confirm grasp before lifting.; Used conservative timings (t_descend 1.5 s, t_lift 1.0 s, t_transport 2.0 s) to avoid too_fast refusals. | no |
| v14 | speed | 7/10 | - | 16.4 s | too_fast @ step 0 ×36, joint_limit @ step 0 ×2 | $0.006 | Simplified go() to only slow down on too_fast refusals, matching the proven example pattern.; Kept normalize_yaw() to clamp wrist yaw to ±45° and avoid joint_limit refusals.; Kept is_holding() check after close_gripper() to confirm grasp before lifting.; Kept grip=0 on the release waypoint so the gripper opens while descending to the bowl.; Kept segments separate (detect, approach, grasp, lift, transport, release, home) for reliability. | no |

## A. Live agent vs frozen policy

|  | Live agent (nemotron_super_vl_nebius) | CaaP policy | Delta |
| --- | --- | --- | --- |
| Seconds per successful episode (median) | 75.4 s | 17.6 s | 4.3x faster |
| of which LLM s / motion s | 54.1 / 20.9 | 0 / 17.6 |  |
| LLM calls per episode | 6.9 | 0 |  |
| Tokens per episode (in / out) | 17.9k / 30.2k | 0 / 0 |  |
| Cost per episode | $0.033 | $0 |  |
| Success (sim) | 6/10 | sim 9/10 |  |
| One-time synthesis | n/a | 10.7 min, 14 iterations, $0.104 |  |
| Cost per 1,000 episodes | $32.57 | $0.104 (synthesis only) |  |

Break-even: 12 episodes on time, 4 episodes on cost (synthesis repaid).

- **Projection:** same token counts at Claude Sonnet 5.5 list price (projection): $0.338 per episode, $338.04 per 1,000 episodes.

## Models

| key | id | provider | weights | role | $ in / 1M | $ out / 1M |
| --- | --- | --- | --- | --- | --- | --- |
| nemotron_super_vl_nebius | nvidia/Nemotron-3.5-Super-VL | nebius | open | coder, agent | $0.30 | $0.90 |

## Assets

- Run directory: `results/simulation/nemotron-default-reasoning/20261202-115149-pick_place_bowl`
- Events: `results/simulation/nemotron-default-reasoning/20261202-115149-pick_place_bowl/events.jsonl`

## Notes

- agent baseline episodes read from results/simulation/nemotron-default-reasoning/20261202-120919-agent
- Seconds are medians over successful episodes; tokens and dollars per episode are means over every attempt.
- Break-even = synthesis cost / (agent cost per episode - policy cost per episode), rounded up to a whole episode, undefined when the policy saves nothing.
- Projections reuse the agent's measured token counts at list prices from config/models.yaml and are not measurements.
