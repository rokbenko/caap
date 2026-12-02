# CaaP lessons

General, reusable facts about this arm and setup, learned by earlier runs.

- Gripper is 0 (closed) to 100 (open); close_gripper() returns the final opening so you can confirm contact.
- Cube yaw is modulo 90; grasp using the detected yaw so the jaws align with the cube.
- refine_cube() hovers over the last look detection and leaves the arm there, so the approach move can be short.
- Cube yaw is modulo 90; always normalize to the smallest wrist angle to avoid joint limits.
- joint_limit refusals cannot be fixed by slowing down; the target pose or yaw must change.
- refine_cube() leaves the arm at the hover pose, so the first approach move can be very short.
- A small value from close_gripper() means the gripper closed on nothing, so grasp height and x/y accuracy matter.
- Keeping a constant wrist yaw through lift and transport avoids wrist-joint limit violations.
- Merging sequential waypoints into a single plan() call removes the overhead of separate plan/execute rounds and is safe when the gripper state does not change between them.
- Setting grip=0 on a release waypoint lets the gripper open while descending, saving the separate open_gripper() dwell time.
- joint_limit refusals on lift are fixed by raising the intermediate waypoint or flattening the wrist yaw, not by slowing down.
- Keeping segments separate makes failures easier to isolate and avoids path-planning refusals from combined waypoints.
- Opening the gripper during the final descent (grip=0 on the release waypoint) saves time without risking the grasp.
- Normalizing cube yaw to the smallest equivalent angle prevents wrist joint-limit refusals.
- Checking is_holding() after close_gripper() confirms the grasp before committing to lift and transport.
- Simpler repair logic (slow down on too_fast) is more reliable than complex multi-reason repair.
- Checking is_holding() after close_gripper() confirms the grasp before committing to lift.
