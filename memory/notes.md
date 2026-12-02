# CaaP lessons

General, reusable facts about this arm and setup, learned by earlier runs.

- Grasp from the refine_cube() estimate rather than the first detection; the error is about 5 mm, so open the jaws wide.
- The bowl walls are 4 cm high, so carry the cube at about 10 cm or higher to clear them.
- Unreachable or too-fast plans are repaired by giving them more time, so keep the times in PARAMS.
- Near the base (x < 0.18 m), a high tool height with the gripper pointing down can hit a joint limit, so use a moderate carry height of about 8 cm.
- A grasp that closes on nothing can be retried by re-looking and re-detecting, since the estimate error is a few mm.
- If many plans are refused as too_fast, raise the default segment durations so the repair loop is not needed.
- Doing the bowl check before the final go_home saves a whole round trip; the pose where the check ends does not matter because go_home follows.
- Merging consecutive waypoints that have the same grip state into one plan removes the stop and settle time between segments.
- too_fast refusals only cost planning time, so aggressive first-try durations with a scaling repair loop are cheap.
- Change one thing at a time in the speed phase. A multi-change candidate that fails 8/10 cannot be traced to a single cause.
- Near the base (x < 0.18 m), keep the carry height moderate (about 8 cm) to stay inside the joint limits.
