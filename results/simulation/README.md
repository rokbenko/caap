# The runs behind the numbers

Everything here was produced on 2 December 2026 by CaaP's own commands, in simulation. Absolute paths were shortened and the event logs were left out. Nothing else was edited.

| Folder | What ran | Read first |
|---|---|---|
| [`nemotron-default-reasoning`](nemotron-default-reasoning) | Nemotron 3.5 Super VL on Nebius Token Factory, default reasoning, as a live agent and as the author of a policy | [report](nemotron-default-reasoning/20261202-115149-pick_place_bowl/REPORT.md), [policy](nemotron-default-reasoning/20261202-115149-pick_place_bowl/policy_final.py) |
| [`nemotron-reasoning-off`](nemotron-reasoning-off) | the same model with reasoning off | [report](nemotron-reasoning-off/20261202-120222-pick_place_bowl/REPORT.md), [policy](nemotron-reasoning-off/20261202-120222-pick_place_bowl/policy_final.py) |
| [`claude-sonnet-5.5`](claude-sonnet-5.5) | Claude Sonnet 5.5, a closed model, for comparison only | [report](claude-sonnet-5.5/20261202-114250-pick_place_bowl/REPORT.md), [policy](claude-sonnet-5.5/20261202-114250-pick_place_bowl/policy_final.py) |
| [`held-out`](held-out) | eight policies on fifty placements no loop has seen, one line per episode | [the table below](#held-out-placements) |
| [`supervisor`](supervisor) | the policy of `nemotron-reasoning-off` on fifty new placements with the supervisor behind it | [every takeover, turn by turn](supervisor/takeovers.md) |
| [`other-task-example`](other-task-example) | five more loops with a prompt that never shows this task | [the change to the prompt](other-task-example/prompt.patch) |

Each loop folder holds every version the model wrote, `policy_v1.py` and up. Comparing two of them shows what the feedback changed. `llm.jsonl` lists every model call with its tokens, seconds and price. The folders that end in `-agent` hold one line per episode of the live agent.

## Held-out placements

The loop trains on placements 0 to 9. The same files were then scored on placements 100 to 149, which no loop has seen:

```text
caap sim run <policy> --seeds 50 --seed-start 100 --speed-scale 0.5
```

| Policy | Placements 0 to 9 | Placements 100 to 149 | Median time on the new ones |
|---|---|---|---|
| the example in the coder's prompt, no model involved | 7 of 10 | 38 of 50 | 12.7 s |
| `nemotron-reasoning-off` | 9 of 10 | 41 of 50 | 13.2 s |
| `nemotron-default-reasoning` | 9 of 10 | 45 of 50 | 18.2 s |
| `claude-sonnet-5.5` | 10 of 10 | 45 of 50 | 12.1 s |
| `policies/seed_policy.py`, written outside the loop | 10 of 10 | 49 of 50 | 14.1 s |
| `other-task-example/claude` | 10 of 10 | 49 of 50 | 18.3 s |
| `other-task-example/nemotron-off-2` | 9 of 10 | 41 of 50 | 19.2 s |
| `other-task-example/nemotron-off-3` | 9 of 10 | 41 of 50 | 16.9 s |

Every episode on the new placements is in [`held-out`](held-out), one file per policy and one line per placement. The example and the baseline did not come out of a loop, so their runs on placements 0 to 9 are there too, with the text of the example. The other scores on placements 0 to 9 are in the reports of the loops.

## A prompt that never shows this task

The coder's prompt holds one example policy so the model knows the file format. The normal example makes a simple attempt at this same task. For these five loops, [`prompt.patch`](other-task-example/prompt.patch) replaced it with an example for another task: hover over the bowl, touch nothing, go home. The skill descriptions and the rules stayed. Only the correctness phase ran, so these policies were not tuned for speed.

| Loop | Versions written | Time | Result in simulation |
|---|---|---|---|
| `claude` | 2 | 1.5 min | 10 of 10 |
| `nemotron-off-1` | 12 | 2.8 min | 0 of 10, gave up |
| `nemotron-off-2` | 5 | 1.9 min | 9 of 10 |
| `nemotron-off-3` | 5 | 1.7 min | 9 of 10 |
| `nemotron-default` | 12 | 6.6 min | 0 of 10, gave up |

## Takeovers by the supervisor

The policy of `nemotron-reasoning-off` on placements 100 to 149 again, this time with Nemotron 3.5 Super VL and its default reasoning as the supervisor, at most 8 turns and 180 seconds per takeover. The run was made once, and the prompt of the supervisor was never changed after its first version:

```text
caap --json sim run policy_final.py --seeds 50 --seed-start 100 --speed-scale 0.5 --supervisor auto
```

| | Success |
|---|---|
| the policy alone | 41 of 50 |
| the policy with its supervisor | 49 of 50 |

9 takeovers, 8 rescued, 66.6 s at the median, $0.017 each and $0.0031 spread over every episode. The one that failed ran out of its 180 seconds with the cube already in the gripper. In simulation the time counts the waiting for the model and the motion of the arm.

All nine began with a policy that returned `failed: ...`, eight times because the gripper had closed on nothing. The other reasons for a takeover (a crash, a timeout, a policy that is wrong about being done) are covered by tests with scripted replies, not by a live run.
