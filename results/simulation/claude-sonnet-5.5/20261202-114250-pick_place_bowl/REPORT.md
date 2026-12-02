# CaaP report: pick_place_bowl

generated 2026-12-02T12:27:27+01:00 · run `results/simulation/claude-sonnet-5.5/20261202-114250-pick_place_bowl`

Task: Pick up the cube and put it in the bowl.

## Result

| metric | value |
| --- | --- |
| Policy | `runs/20261202-114250-pick_place_bowl/policy_final.py` |
| Simulation | 10/10 |
| Real arm | - |
| Time per episode (median, motion only) | 12.3 s |
| First correct version | 13.1 s |
| Physical floor at vmax | - |
| LLM calls at run time | 0 |
| Cost per episode at run time | $0 |

## One-time synthesis cost

| metric | value |
| --- | --- |
| Wall-clock | 1.8 min |
| Iterations (versions written) | 4 |
| Simulation batches | 4 |
| Real trials | 0 |
| LLM calls | 4 |
| Tokens in / out | 28.4k / 10.5k |
| Dollars | $0.162 |

### Versions

| version | phase | sim | real | median | refusals | $ | what changed | kept |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1 | correctness | 8/10 | - | 13.5 s | too_fast @ step 0 ×40, joint_limit @ step 0 ×8 | $0.024 | First version, so this is the plan. Look, then refine_cube to hover above the cube with the jaws open, descend and grasp at the detected yaw, lift, carry over the bowl, release, go home.; Every motion goes through a go() helper that plans first and, on too_fast, stretches the times and retries, at most twice. After that it falls back to move_to.; The grasp is verified with is_holding(). If the gripper closed on nothing, it reopens and retries once from a fresh look.; The cube is released high over the bowl centre, above the 4 cm walls (release z 0.09). Then the arm goes home and cube_in_bowl() decides the result.; All tunables (heights, times, offsets, force) are in PARAMS, with x_off and y_off defaulting to 0. | yes |
| v2 | correctness | 10/10 | - | 13.1 s | too_fast @ step 0 ×21 | $0.041 | Seeds 2 and 3 had joint_limit refusals on the lift, both with the cube near the base (x≈0.16–0.18). A tip height of 0.13 m is not reachable there with the gripper pointing down. I lowered lift_z to 0.08 m, which still clears the 4 cm walls with the cube held.; If the lift is still refused with joint_limit, lift_go retries at the lower heights in lift_z_fallbacks (two retries at most) before failing.; The go() helper now also repairs joint_limit by lowering the waypoint heights.; Initial step times are longer (descend 1.1 s, transport 1.8 s) to cut the 40 too_fast refusals.; The rest is unchanged: 8/10 seeds already succeeded, so I left the grasp and release logic alone. | yes |
| v3 | speed | 0/10 | - | - | too_fast @ step 0 ×94, too_fast @ step 1 ×2 | $0.052 | Merged the lift and the transport into one two-waypoint plan. The last waypoint carries grip 0, so the jaws open during the final approach over the bowl. The separate release step is gone unless the gripper still reads closed.; Shortened the look to 0.6 s and the hover height to 0.04 m. This cuts the approach and descent time, since the 1.4 s detect and 2.36 s approach segments were the slow front end.; The descent to the grasp is now 0.5 s, the gripper opens to 60 in 0.2 s and closes in 0.3 s, and the lift and transport times are tighter. too_fast refusals cost no robot time, so aggressive first guesses are fine, and time_stretch is 1.25 so a repair adds little.; Kept the proven safety logic: lift_z of 0.08 m with fallbacks for the joint limit near the base, the is_holding check with one retry, and the status check. 10/10 sim success is the baseline to protect.; go_home is asked for a short duration and the speed limit stretches it as needed. Home was the slowest segment, at 3.6 s. | no |
| v4 | speed | 10/10 | - | 12.3 s | too_fast @ step 0 ×41 | $0.045 | The merged candidate scored 0/10, and I can't tell which of its changes caused that. I went back to the accepted version's logic and changed only a few timing PARAMS.; Reverted the risky edits: hover height 0.07 m, jaws at 100, release as a separate open at the bowl, and the default go_home. Any of these could have broken the grasp or the drop.; Shortened t_descend from 1.1 to 0.8 s, t_lift from 0.9 to 0.7 s, t_transport from 1.8 to 1.4 s, and t_look from 1.0 to 0.6 s. A too_fast refusal costs no robot time, and time_stretch is 1.25, so a repair adds little.; Kept the proven safety logic: lift_z of 0.08 m with fallbacks for the joint limit near the base, the is_holding retry, and the status check. | yes |

## A. Live agent vs frozen policy

|  | Live agent (claude_sonnet) | CaaP policy | Delta |
| --- | --- | --- | --- |
| Seconds per successful episode (median) | 21.1 s | 12.3 s | 1.7x faster |
| of which LLM s / motion s | 7.7 / 13.3 | 0 / 12.3 |  |
| LLM calls per episode | 3.7 | 0 |  |
| Tokens per episode (in / out) | 10.9k / 1.1k | 0 / 0 |  |
| Cost per episode | $0.033 | $0 |  |
| Success (sim) | 10/10 | sim 10/10 |  |
| One-time synthesis | n/a | 1.8 min, 4 iterations, $0.162 |  |
| Cost per 1,000 episodes | $32.76 | $0.162 (synthesis only) |  |

Break-even: 13 episodes on time, 5 episodes on cost (synthesis repaid).

## Models

| key | id | provider | weights | role | $ in / 1M | $ out / 1M |
| --- | --- | --- | --- | --- | --- | --- |
| claude_sonnet | claude-sonnet-5-5 | anthropic | closed | coder, agent | $2.00 | $10.00 |

## Assets

- Run directory: `results/simulation/claude-sonnet-5.5/20261202-114250-pick_place_bowl`
- Events: `results/simulation/claude-sonnet-5.5/20261202-114250-pick_place_bowl/events.jsonl`

## Notes

- agent baseline episodes read from results/simulation/claude-sonnet-5.5/20261202-122339-agent
- Seconds are medians over successful episodes; tokens and dollars per episode are means over every attempt.
- Break-even = synthesis cost / (agent cost per episode - policy cost per episode), rounded up to a whole episode, undefined when the policy saves nothing.
- Projections reuse the agent's measured token counts at list prices from config/models.yaml and are not measurements.
