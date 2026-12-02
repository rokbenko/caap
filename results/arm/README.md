# On the physical arm, 2 December 2026

Every run of `caap real run` on the SO-101 that day, in order, the failed ones too. A paper ball and a cut-down coffee cup stood in for the cube and the bowl. The ball lay on one taught spot, so the camera was not used to find it. No model was called in any of these runs. Success is the verdict of the person at the arm, because the automatic bowl check had not been calibrated.

| Time | Policy | Written by | Speed scale | Success | Seconds | What happened |
|---|---|---|---|---|---|---|
| 13:41 | [`seed_policy.py`](20261202-134159-real-pick_place_bowl/policy.py) | outside the loop | 0.3 | 0 of 1 | 22.5 | dry run on an empty table, on purpose |
| 14:01 | [`seed_policy_arm.py`](20261202-140117-real-pick_place_bowl/policy.py) | outside the loop | 0.3 | 0 of 1 | 31.1 | the gripper stayed too high, the height was being set |
| 14:04 | [`seed_policy_arm.py`](20261202-140414-real-pick_place_bowl/policy.py) | outside the loop | 0.3 | 0 of 1 | - | stopped by the operator while the height was being set |
| 14:06 | [`seed_policy_arm.py`](20261202-140615-real-pick_place_bowl/policy.py) | outside the loop | 0.3 | 0 of 1 | - | stopped by the operator while the height was being set |
| 14:08 | [`seed_policy_arm.py`](20261202-140820-real-pick_place_bowl/policy.py) | outside the loop | 0.3 | 0 of 1 | 37.1 | final height, missed |
| 14:09 | [`seed_policy_arm.py`](20261202-140940-real-pick_place_bowl/policy.py) | outside the loop | 0.3 | 1 of 1 | 25.3 | final height, the paper ball is in the cup |
| 14:14 | [`20261202-120222-pick_place_bowl/policy_final.py`](20261202-141417-real-pick_place_bowl/policy.py) | Nemotron 3.5 Super VL | 0.65 | 0 of 2 | 6.8, 6.8 | picked the ball up, then believed that it held nothing and let go |
| 14:18 | [`20261202-120222-pick_place_bowl/policy_final.py`](20261202-141831-real-pick_place_bowl/policy.py) | Nemotron 3.5 Super VL | 0.65 | 2 of 3 | 15.2, 15.3, 7.0 | jaw limit lowered, firmer ball: two successes, then the third trial ended at the grasp |
| 14:22 | [`20261202-120222-pick_place_bowl/policy_final.py`](20261202-142226-real-pick_place_bowl/policy.py) | Nemotron 3.5 Super VL | 0.65 | 1 of 1 | 15.1 | nothing changed, one more success |

| Policies | Success in all runs |
|---|---|
| the baseline, written outside the loop | 1 of 6 |
| written by Nemotron 3.5 Super VL | 3 of 6 |

[`calibration`](calibration) holds the poses, the taught spot and the height of the hand these runs were made with, and the text of the baseline. They fit this arm and this table only, so they are not the defaults in `config/`. The comparison with a live agent is simulation only. No live agent has run on the arm.
