window.CAAP = {
 "built": "2026-12-02T14:24+01:00",
 "repo": "https://github.com/rokbenko/caap",
 "facts": {
  "ifr": {
   "value": "603,307",
   "text": "industrial robots installed worldwide in 2025",
   "source": "IFR, World Robotics 2026",
   "url": "https://ifr.org/img/worldrobotics/Executive_Summary_WR_2026_-_Industrial_Robots.pdf"
  },
  "shah": {
   "value": "4 to 5 times",
   "text": "the price of the robot is what integration generally costs (Julie Shah, MIT, second-hand, no study named)",
   "source": "MIT Sloan, 2021",
   "url": "https://mitsloan.mit.edu/ideas-made-to-matter/how-smaller-firms-can-harness-potential-collaborative-robots"
  },
  "amp1": {
   "value": "211 of 280 s",
   "text": "per successful real-world trial were spent waiting for the model to reason (Apple AMP1)",
   "source": "arXiv 2611.09892, Table 1",
   "url": "https://arxiv.org/abs/2611.09892"
  }
 },
 "runs": {
  "nemotron": {
   "generated_at": "2026-12-02T12:30:35+01:00",
   "task": {
    "name": "pick_place_bowl",
    "text": "Pick up the cube and put it in the bowl.",
    "coder": "Nemotron 3.5 Super VL via Nebius Token Factory",
    "judge": "Nemotron 3.5 Super VL via Nebius Token Factory"
   },
   "synthesis": {
    "minutes": 10.744089059034984,
    "iterations": 14,
    "sim_runs": 14,
    "real_trials": 0,
    "llm_calls": 13,
    "tokens_in": 69869,
    "tokens_out": 91985,
    "usd": 0.10374720000000001,
    "versions": [
     {
      "version": 1,
      "phase": "correctness",
      "sim_success": 0,
      "sim_total": 10,
      "median_time_s": null,
      "refusals": {
       "too_fast@0": 19,
       "joint_limit@0": 27
      },
      "changes": [
       "Plan: look() → detect_cube() → refine_cube() to get the grasp pose, then execute approach, grasp, lift, transport, release, and home segments.",
       "Use s.plan() with up to two slow-down retries on refusal; fall back to \"failed\" if it still refuses.",
       "Check s.status() after each motion and call s.recover() at most once on error.",
       "Grasp at the refine_cube() result with x_off / y_off corrections from PARAMS (default 0.0).",
       "End at HOME with the gripper open and verify with s.cube_in_bowl()."
      ],
      "real_success": null,
      "real_total": null,
      "accepted": true,
      "usd": 0.011492400000000002
     },
     {
      "version": 2,
      "phase": "correctness",
      "sim_success": 3,
      "sim_total": 10,
      "median_time_s": 17.26,
      "refusals": {
       "too_fast@0": 26,
       "joint_limit@0": 3
      },
      "changes": [
       "Normalize cube yaw to [-45, 45] degrees to minimize wrist roll and avoid joint-limit refusals.",
       "Smarter plan repair: on too_fast increase step time; on joint_limit/unreachable raise z slightly and/or rotate yaw by 90° (cube is symmetric).",
       "Slightly higher grasp_z (0.025) and lower lift_z (0.12) to stay clear of joint limits while grasping and lifting.",
       "Keep the same segment structure: detect → approach → grasp → lift → transport → release → home."
      ],
      "real_success": null,
      "real_total": null,
      "accepted": true,
      "usd": 0.0100023
     },
     {
      "version": 3,
      "phase": "correctness",
      "sim_success": 7,
      "sim_total": 10,
      "median_time_s": 18.32,
      "refusals": {
       "too_fast@0": 24,
       "joint_limit@0": 6
      },
      "changes": [
       "Increased all move durations to reduce too_fast refusals.",
       "Lowered grasp_z to 0.015 m so the jaws engage the cube’s sides rather than passing over it.",
       "Added an explicit s.open_gripper() before the approach to guarantee the jaws are fully open.",
       "Kept yaw normalization to [-45, 45] to avoid wrist joint limits.",
       "Simplified release: descend to release_z, open, then go home (removed the extra lift)."
      ],
      "real_success": null,
      "real_total": null,
      "accepted": true,
      "usd": 0.010524299999999999
     },
     {
      "version": 4,
      "phase": "correctness",
      "sim_success": 7,
      "sim_total": 10,
      "median_time_s": 20.02,
      "refusals": {
       "too_fast@0": 21,
       "joint_limit@0": 6
      },
      "changes": [
       "Lowered grasp_z to 0.01 m so the jaws engage the cube’s sides instead of passing over it.",
       "Increased all move durations to reduce too_fast refusals.",
       "Lift now uses yaw = 0° (neutral wrist) instead of the grasp yaw to avoid wrist joint limits at the workspace edge.",
       "Kept joint_limit repair: raise z slightly and rotate yaw by 90° (cube is symmetric)."
      ],
      "real_success": null,
      "real_total": null,
      "accepted": true,
      "usd": 0.010724400000000002
     },
     {
      "version": 5,
      "phase": "correctness",
      "sim_success": 7,
      "sim_total": 10,
      "median_time_s": 19.12,
      "refusals": {
       "too_fast@0": 16,
       "joint_limit@0": 6
      },
      "changes": [
       "Raised grasp_z to 0.02 m so the jaws close on the cube’s sides instead of passing under it.",
       "Kept the grasp yaw through lift and transport to avoid wrist roll near the workspace edge (the main cause of joint_limit on lift).",
       "Increased all move durations further to cut down too_fast refusals.",
       "joint_limit repair now raises z and resets yaw to neutral (0°) rather than rolling the wrist by 90°."
      ],
      "real_success": null,
      "real_total": null,
      "accepted": true,
      "usd": 0.0080739
     },
     {
      "version": 6,
      "phase": "correctness",
      "sim_success": 7,
      "sim_total": 10,
      "median_time_s": 20.12,
      "refusals": {
       "too_fast@0": 9,
       "too_fast@1": 7,
       "joint_limit@1": 6
      },
      "changes": [
       "Split lift into a small clearance move at grasp yaw, then a reoriented lift to carry height at neutral yaw to avoid wrist joint limits.",
       "Lowered grasp_z to 0.015 m to better engage the cube sides.",
       "Increased move durations to reduce too_fast refusals.",
       "joint_limit repair now raises z more aggressively and resets yaw to neutral."
      ],
      "real_success": null,
      "real_total": null,
      "accepted": true,
      "usd": 0.009776100000000001
     },
     {
      "version": 7,
      "phase": "correctness",
      "sim_success": 7,
      "sim_total": 10,
      "median_time_s": 21.72,
      "refusals": {
       "too_fast@0": 9,
       "joint_limit@0": 6
      },
      "changes": [
       "Removed the mid-air yaw reorientation during lift; the arm now keeps the grasp yaw from approach through release to avoid joint_limit on the lift waypoint.",
       "Lowered grasp_z to 0.01 m so the jaws close lower on the cube sides and reduce “closed on nothing” failures.",
       "Increased all move durations further to suppress too_fast refusals.",
       "Kept the joint_limit repair that raises z and resets yaw to neutral as a fallback."
      ],
      "real_success": null,
      "real_total": null,
      "accepted": true,
      "usd": 0.006168
     },
     {
      "version": 8,
      "phase": "correctness",
      "sim_success": 7,
      "sim_total": 10,
      "median_time_s": 21.06,
      "refusals": {
       "too_fast@0": 9,
       "too_fast@1": 7,
       "joint_limit@1": 6
      },
      "changes": [
       "Removed the redundant approach waypoint since refine_cube() already leaves the arm at the hover pose; descend directly to grasp to eliminate too_fast@0 on approach.",
       "Raised grasp_z to 0.02 m so the jaws close on the cube sides rather than passing under it, fixing “closed on nothing”.",
       "Split lift into two waypoints (clear then full height) at the same grasp yaw to give the arm a gentler path and reduce joint_limit on the lift.",
       "Increased all move durations further to suppress too_fast refusals."
      ],
      "real_success": null,
      "real_total": null,
      "accepted": true,
      "usd": 0.0088827
     },
     {
      "version": 9,
      "phase": "correctness",
      "sim_success": 7,
      "sim_total": 10,
      "median_time_s": 18.32,
      "refusals": {
       "too_fast@0": 24,
       "joint_limit@0": 6
      },
      "changes": [
       "start from the seed policy"
      ],
      "real_success": null,
      "real_total": null,
      "accepted": true,
      "usd": 0.0
     },
     {
      "version": 10,
      "phase": "correctness",
      "sim_success": 9,
      "sim_total": 10,
      "median_time_s": 17.62,
      "refusals": {
       "too_fast@0": 23
      },
      "changes": [
       "PARAMS edit 1"
      ],
      "real_success": null,
      "real_total": null,
      "accepted": true,
      "usd": 0.005364600000000001
     },
     {
      "version": 11,
      "phase": "speed",
      "sim_success": 9,
      "sim_total": 10,
      "median_time_s": 15.44,
      "refusals": {
       "too_fast@0": 14,
       "too_fast@1": 10
      },
      "changes": [
       "Merged lift and transport into one plan() call with two waypoints, removing a full plan/execute round-trip and saving roughly one second.",
       "Dropped the separate approach segment; the arm descends directly from the refine_cube hover pose to grasp_z, eliminating the approach waypoint and its too_fast refusals.",
       "Lowered lift_z to 0.08 m and release_z to 0.02 m to shorten vertical travel while keeping safe clearance.",
       "Open the gripper during the final descent by setting grip=0 on the release waypoint, removing a separate open_gripper() dwell before home.",
       "Shortened all move durations and used a 1.6× repair multiplier on too_fast refusals to stay close to the speed floor without triggering refusals."
      ],
      "real_success": null,
      "real_total": null,
      "accepted": false,
      "usd": 0.0079932
     },
     {
      "version": 12,
      "phase": "speed",
      "sim_success": 9,
      "sim_total": 10,
      "median_time_s": 16.06,
      "refusals": {
       "too_fast@0": 33
      },
      "changes": [
       "Kept all segments separate (detect, approach, grasp, lift, transport, release, home) for reliability instead of merging lift and transport.",
       "Used grip=0 on the release waypoint so the gripper opens while descending to the bowl, saving a separate open_gripper() call.",
       "Added normalize_yaw() to keep wrist yaw within ±45° and avoid joint_limit refusals.",
       "Set t_descend to 1.5 s and t_lift to 1.0 s for safer, more reliable motion profiles.",
       "Open the gripper in the approach segment before descending to grasp."
      ],
      "real_success": null,
      "real_total": null,
      "accepted": false,
      "usd": 0.0043224000000000005
     },
     {
      "version": 13,
      "phase": "speed",
      "sim_success": 7,
      "sim_total": 10,
      "median_time_s": 16.06,
      "refusals": {
       "too_fast@0": 29,
       "joint_limit@0": 6
      },
      "changes": [
       "Added normalize_yaw() to keep wrist yaw within ±45° and avoid joint_limit refusals.",
       "Kept all segments separate (detect, approach, grasp, lift, transport, release, home) for reliability.",
       "Used grip=0 on the release waypoint so the gripper opens while descending to the bowl.",
       "Added is_holding() check after close_gripper() to confirm grasp before lifting.",
       "Used conservative timings (t_descend 1.5 s, t_lift 1.0 s, t_transport 2.0 s) to avoid too_fast refusals."
      ],
      "real_success": null,
      "real_total": null,
      "accepted": false,
      "usd": 0.0043773
     },
     {
      "version": 14,
      "phase": "speed",
      "sim_success": 7,
      "sim_total": 10,
      "median_time_s": 16.42,
      "refusals": {
       "too_fast@0": 36,
       "joint_limit@0": 2
      },
      "changes": [
       "Simplified go() to only slow down on too_fast refusals, matching the proven example pattern.",
       "Kept normalize_yaw() to clamp wrist yaw to ±45° and avoid joint_limit refusals.",
       "Kept is_holding() check after close_gripper() to confirm grasp before lifting.",
       "Kept grip=0 on the release waypoint so the gripper opens while descending to the bowl.",
       "Kept segments separate (detect, approach, grasp, lift, transport, release, home) for reliability."
      ],
      "real_success": null,
      "real_total": null,
      "accepted": false,
      "usd": 0.0060456
     }
    ]
   },
   "policy": {
    "path": "runs/20261202-115149-pick_place_bowl/policy_final.py",
    "sim_success": 9,
    "sim_total": 10,
    "real_success": 0,
    "real_total": 0,
    "median_time_s": 17.62,
    "first_time_s": 17.62,
    "floor_s": null,
    "llm_calls": 0,
    "usd_per_episode": 0.0
   },
   "agent": {
    "model_key": "nemotron_super_vl_nebius",
    "backend": "sim",
    "episodes": 10,
    "successes": 6,
    "median_wall_s": 75.444,
    "median_llm_s": 54.144000000000005,
    "median_motion_s": 20.939999999999998,
    "calls_per_episode": 6.9,
    "tokens_in_per_episode": 17886.8,
    "tokens_out_per_episode": 30226.7,
    "usd_per_episode": 0.03257007
   },
   "compare": {
    "speedup": 4.281725312145289,
    "breakeven_episodes_time": 12.0,
    "breakeven_episodes_usd": 4.0,
    "cost_per_1000_agent": 32.57007,
    "cost_per_1000_caap": 0.10374720000000001,
    "projection": [
     {
      "label": "same token counts at Claude Sonnet 5.5 list price (projection)",
      "model_key": "claude_sonnet",
      "price_in": 2.0,
      "price_out": 10.0,
      "usd_per_episode": 0.33804059999999997,
      "usd_per_1000": 338.0406,
      "projection": true
     }
    ]
   },
   "models": [
    {
     "key": "nemotron_super_vl_nebius",
     "id": "nvidia/Nemotron-3.5-Super-VL",
     "provider": "nebius",
     "open_weights": true,
     "role": "coder, agent",
     "price_in": 0.3,
     "price_out": 0.9
    }
   ],
   "supervisor": null
  },
  "nemotron_off": {
   "generated_at": "2026-12-02T12:27:28+01:00",
   "task": {
    "name": "pick_place_bowl",
    "text": "Pick up the cube and put it in the bowl.",
    "coder": "Nemotron 3.5 Super VL via Nebius Token Factory (reasoning none)",
    "judge": "Nemotron 3.5 Super VL via Nebius Token Factory"
   },
   "synthesis": {
    "minutes": 1.763230530420939,
    "iterations": 8,
    "sim_runs": 8,
    "real_trials": 0,
    "llm_calls": 8,
    "tokens_in": 39027,
    "tokens_out": 6349,
    "usd": 0.0174222,
    "versions": [
     {
      "version": 1,
      "phase": "correctness",
      "sim_success": 0,
      "sim_total": 10,
      "median_time_s": null,
      "refusals": {
       "too_fast@0": 14,
       "joint_limit@0": 9
      },
      "changes": [
       "look() then detect_cube() to locate the cube from the taught camera pose",
       "refine_cube() for a better grasp estimate, then descend with jaws open at the cube yaw",
       "close the gripper, verify with is_holding(), then lift straight up",
       "transport to the bowl centre at lift height, open the gripper to release",
       "go_home() and confirm with cube_in_bowl(); return \"done\" only on success"
      ],
      "real_success": null,
      "real_total": null,
      "accepted": true,
      "usd": 0.0016437000000000001
     },
     {
      "version": 2,
      "phase": "correctness",
      "sim_success": 9,
      "sim_total": 10,
      "median_time_s": 15.42,
      "refusals": {
       "too_fast@0": 15
      },
      "changes": [
       "Reduced lift_z from 0.15 to 0.10 m to stay within joint limits while clearing the cube",
       "Increased all segment durations to avoid too_fast refusals (approach 2.0 s, descend 1.5 s, lift 1.5 s, transport 2.0 s)",
       "Kept the same detect → approach → grasp → lift → transport → release → home sequence"
      ],
      "real_success": null,
      "real_total": null,
      "accepted": true,
      "usd": 0.0021158999999999996
     },
     {
      "version": 3,
      "phase": "correctness",
      "sim_success": 9,
      "sim_total": 10,
      "median_time_s": 15.92,
      "refusals": {
       "too_fast@0": 15
      },
      "changes": [
       "Increased t_descend from 1.5 to 2.0 s to eliminate too_fast refusals on the grasp descent",
       "Kept lift_z at 0.10 m to stay within joint limits",
       "Kept all other durations generous to avoid too_fast refusals"
      ],
      "real_success": null,
      "real_total": null,
      "accepted": true,
      "usd": 0.0024591
     },
     {
      "version": 4,
      "phase": "correctness",
      "sim_success": 9,
      "sim_total": 10,
      "median_time_s": 16.92,
      "refusals": {
       "too_fast@0": 15
      },
      "changes": [
       "Increased t_descend from 2.0 to 3.0 s to eliminate too_fast refusals on the grasp descent",
       "Kept lift_z at 0.10 m to stay within joint limits",
       "Kept all other durations generous to avoid too_fast refusals"
      ],
      "real_success": null,
      "real_total": null,
      "accepted": true,
      "usd": 0.0024222
     },
     {
      "version": 5,
      "phase": "speed",
      "sim_success": 0,
      "sim_total": 10,
      "median_time_s": null,
      "refusals": {
       "too_fast@0": 24
      },
      "changes": [
       "Merged approach and descend into one waypoint (hover→grasp) to save time",
       "Merged lift and transport into one waypoint (lift→bowl) to save time",
       "Reduced all t_arrive values to the minimum that avoids too_fast refusals",
       "Lowered hover_z to 0.04 m to shorten travel distance",
       "Open gripper during final descent over the bowl (grip=0 at bowl waypoint)"
      ],
      "real_success": null,
      "real_total": null,
      "accepted": false,
      "usd": 0.0022161
     },
     {
      "version": 6,
      "phase": "speed",
      "sim_success": 9,
      "sim_total": 10,
      "median_time_s": 13.82,
      "refusals": {
       "too_fast@0": 28
      },
      "changes": [
       "Reduced t_approach from 2.0 to 1.5 s",
       "Reduced t_descend from 1.5 to 1.0 s",
       "Reduced t_lift from 1.5 to 1.0 s",
       "Reduced t_transport from 2.0 to 1.5 s",
       "Kept the same waypoint structure as the accepted base policy"
      ],
      "real_success": null,
      "real_total": null,
      "accepted": true,
      "usd": 0.002217
     },
     {
      "version": 7,
      "phase": "speed",
      "sim_success": 0,
      "sim_total": 10,
      "median_time_s": null,
      "refusals": {
       "too_fast@0": 24
      },
      "changes": [
       "Merged approach and descend into one waypoint (hover→grasp) to save time",
       "Merged lift and transport into one waypoint (lift→bowl) to save time",
       "Reduced all t_arrive values to the minimum that avoids too_fast refusals",
       "Lowered hover_z to 0.04 m to shorten travel distance",
       "Open gripper during final descent over the bowl (grip=0 at bowl waypoint)"
      ],
      "real_success": null,
      "real_total": null,
      "accepted": false,
      "usd": 0.0021456
     },
     {
      "version": 8,
      "phase": "speed",
      "sim_success": 9,
      "sim_total": 10,
      "median_time_s": 13.22,
      "refusals": {
       "too_fast@0": 39
      },
      "changes": [
       "Reduced t_approach from 1.5 to 1.2 s",
       "Reduced t_descend from 1.0 to 0.8 s",
       "Reduced t_lift from 1.0 to 0.8 s",
       "Reduced t_transport from 1.5 to 1.2 s"
      ],
      "real_success": null,
      "real_total": null,
      "accepted": true,
      "usd": 0.0022026
     }
    ]
   },
   "policy": {
    "path": "runs/20261202-120222-pick_place_bowl/policy_final.py",
    "sim_success": 9,
    "sim_total": 10,
    "real_success": 0,
    "real_total": 0,
    "median_time_s": 13.22,
    "first_time_s": 15.42,
    "floor_s": null,
    "llm_calls": 0,
    "usd_per_episode": 0.0
   },
   "agent": {
    "model_key": "nemotron_super_vl_nebius:none",
    "backend": "sim",
    "episodes": 10,
    "successes": 0,
    "median_wall_s": null,
    "median_llm_s": null,
    "median_motion_s": null,
    "calls_per_episode": 10.0,
    "tokens_in_per_episode": 23094.9,
    "tokens_out_per_episode": 1596.2,
    "usd_per_episode": 0.00836505
   },
   "compare": {
    "speedup": null,
    "breakeven_episodes_time": null,
    "breakeven_episodes_usd": 3.0,
    "cost_per_1000_agent": 8.36505,
    "cost_per_1000_caap": 0.0174222,
    "projection": [
     {
      "label": "same token counts at Claude Sonnet 5.5 list price (projection)",
      "model_key": "claude_sonnet",
      "price_in": 2.0,
      "price_out": 10.0,
      "usd_per_episode": 0.0621518,
      "usd_per_1000": 62.1518,
      "projection": true
     }
    ]
   },
   "models": [
    {
     "key": "nemotron_super_vl_nebius:none",
     "id": "nemotron_super_vl_nebius:none",
     "provider": "",
     "open_weights": false,
     "role": "coder, agent",
     "price_in": null,
     "price_out": null
    }
   ],
   "supervisor": null
  },
  "claude": {
   "generated_at": "2026-12-02T12:27:27+01:00",
   "task": {
    "name": "pick_place_bowl",
    "text": "Pick up the cube and put it in the bowl.",
    "coder": "Claude Sonnet 5.5 via Anthropic API",
    "judge": "Nemotron 3.5 Super VL via Nebius Token Factory"
   },
   "synthesis": {
    "minutes": 1.8235005895296732,
    "iterations": 4,
    "sim_runs": 4,
    "real_trials": 0,
    "llm_calls": 4,
    "tokens_in": 28382,
    "tokens_out": 10534,
    "usd": 0.162104,
    "versions": [
     {
      "version": 1,
      "phase": "correctness",
      "sim_success": 8,
      "sim_total": 10,
      "median_time_s": 13.54,
      "refusals": {
       "too_fast@0": 40,
       "joint_limit@0": 8
      },
      "changes": [
       "First version, so this is the plan. Look, then refine_cube to hover above the cube with the jaws open, descend and grasp at the detected yaw, lift, carry over the bowl, release, go home.",
       "Every motion goes through a go() helper that plans first and, on too_fast, stretches the times and retries, at most twice. After that it falls back to move_to.",
       "The grasp is verified with is_holding(). If the gripper closed on nothing, it reopens and retries once from a fresh look.",
       "The cube is released high over the bowl centre, above the 4 cm walls (release z 0.09). Then the arm goes home and cube_in_bowl() decides the result.",
       "All tunables (heights, times, offsets, force) are in PARAMS, with x_off and y_off defaulting to 0."
      ],
      "real_success": null,
      "real_total": null,
      "accepted": true,
      "usd": 0.024408
     },
     {
      "version": 2,
      "phase": "correctness",
      "sim_success": 10,
      "sim_total": 10,
      "median_time_s": 13.1,
      "refusals": {
       "too_fast@0": 21
      },
      "changes": [
       "Seeds 2 and 3 had joint_limit refusals on the lift, both with the cube near the base (x≈0.16–0.18). A tip height of 0.13 m is not reachable there with the gripper pointing down. I lowered lift_z to 0.08 m, which still clears the 4 cm walls with the cube held.",
       "If the lift is still refused with joint_limit, lift_go retries at the lower heights in lift_z_fallbacks (two retries at most) before failing.",
       "The go() helper now also repairs joint_limit by lowering the waypoint heights.",
       "Initial step times are longer (descend 1.1 s, transport 1.8 s) to cut the 40 too_fast refusals.",
       "The rest is unchanged: 8/10 seeds already succeeded, so I left the grasp and release logic alone."
      ],
      "real_success": null,
      "real_total": null,
      "accepted": true,
      "usd": 0.041112
     },
     {
      "version": 3,
      "phase": "speed",
      "sim_success": 0,
      "sim_total": 10,
      "median_time_s": null,
      "refusals": {
       "too_fast@0": 94,
       "too_fast@1": 2
      },
      "changes": [
       "Merged the lift and the transport into one two-waypoint plan. The last waypoint carries grip 0, so the jaws open during the final approach over the bowl. The separate release step is gone unless the gripper still reads closed.",
       "Shortened the look to 0.6 s and the hover height to 0.04 m. This cuts the approach and descent time, since the 1.4 s detect and 2.36 s approach segments were the slow front end.",
       "The descent to the grasp is now 0.5 s, the gripper opens to 60 in 0.2 s and closes in 0.3 s, and the lift and transport times are tighter. too_fast refusals cost no robot time, so aggressive first guesses are fine, and time_stretch is 1.25 so a repair adds little.",
       "Kept the proven safety logic: lift_z of 0.08 m with fallbacks for the joint limit near the base, the is_holding check with one retry, and the status check. 10/10 sim success is the baseline to protect.",
       "go_home is asked for a short duration and the speed limit stretches it as needed. Home was the slowest segment, at 3.6 s."
      ],
      "real_success": null,
      "real_total": null,
      "accepted": false,
      "usd": 0.051618
     },
     {
      "version": 4,
      "phase": "speed",
      "sim_success": 10,
      "sim_total": 10,
      "median_time_s": 12.32,
      "refusals": {
       "too_fast@0": 41
      },
      "changes": [
       "The merged candidate scored 0/10, and I can't tell which of its changes caused that. I went back to the accepted version's logic and changed only a few timing PARAMS.",
       "Reverted the risky edits: hover height 0.07 m, jaws at 100, release as a separate open at the bowl, and the default go_home. Any of these could have broken the grasp or the drop.",
       "Shortened t_descend from 1.1 to 0.8 s, t_lift from 0.9 to 0.7 s, t_transport from 1.8 to 1.4 s, and t_look from 1.0 to 0.6 s. A too_fast refusal costs no robot time, and time_stretch is 1.25, so a repair adds little.",
       "Kept the proven safety logic: lift_z of 0.08 m with fallbacks for the joint limit near the base, the is_holding retry, and the status check."
      ],
      "real_success": null,
      "real_total": null,
      "accepted": true,
      "usd": 0.044966
     }
    ]
   },
   "policy": {
    "path": "runs/20261202-114250-pick_place_bowl/policy_final.py",
    "sim_success": 10,
    "sim_total": 10,
    "real_success": 0,
    "real_total": 0,
    "median_time_s": 12.32,
    "first_time_s": 13.1,
    "floor_s": null,
    "llm_calls": 0,
    "usd_per_episode": 0.0
   },
   "agent": {
    "model_key": "claude_sonnet",
    "backend": "sim",
    "episodes": 10,
    "successes": 10,
    "median_wall_s": 21.116500000000002,
    "median_llm_s": 7.6545,
    "median_motion_s": 13.32,
    "calls_per_episode": 3.7,
    "tokens_in_per_episode": 10914.3,
    "tokens_out_per_episode": 1093.0,
    "usd_per_episode": 0.0327586
   },
   "compare": {
    "speedup": 1.7140016233766235,
    "breakeven_episodes_time": 13.0,
    "breakeven_episodes_usd": 5.0,
    "cost_per_1000_agent": 32.7586,
    "cost_per_1000_caap": 0.162104,
    "projection": []
   },
   "models": [
    {
     "key": "claude_sonnet",
     "id": "claude-sonnet-5-5",
     "provider": "anthropic",
     "open_weights": false,
     "role": "coder, agent",
     "price_in": 2.0,
     "price_out": 10.0
    }
   ],
   "supervisor": null
  }
 },
 "heldout": [
  {
   "policy": "the example in the coder's prompt, no model involved",
   "trained": "7 of 10",
   "heldout": "38 of 50",
   "median": "12.7 s"
  },
  {
   "policy": "nemotron-reasoning-off",
   "trained": "9 of 10",
   "heldout": "41 of 50",
   "median": "13.2 s"
  },
  {
   "policy": "nemotron-default-reasoning",
   "trained": "9 of 10",
   "heldout": "45 of 50",
   "median": "18.2 s"
  },
  {
   "policy": "claude-sonnet-5.5",
   "trained": "10 of 10",
   "heldout": "45 of 50",
   "median": "12.1 s"
  },
  {
   "policy": "policies/seed_policy.py, written outside the loop",
   "trained": "10 of 10",
   "heldout": "49 of 50",
   "median": "14.1 s"
  },
  {
   "policy": "other-task-example/claude",
   "trained": "10 of 10",
   "heldout": "49 of 50",
   "median": "18.3 s"
  },
  {
   "policy": "other-task-example/nemotron-off-2",
   "trained": "9 of 10",
   "heldout": "41 of 50",
   "median": "19.2 s"
  },
  {
   "policy": "other-task-example/nemotron-off-3",
   "trained": "9 of 10",
   "heldout": "41 of 50",
   "median": "16.9 s"
  }
 ],
 "supervisor": {
  "command": "caap --json sim run policy_final.py --seeds 50 --seed-start 100 --speed-scale 0.5 --supervisor auto",
  "policy": "results/simulation/nemotron-reasoning-off/20261202-120222-pick_place_bowl/policy_final.py",
  "code": "commit 388dbb4",
  "episodes": 50,
  "policy_success": 41,
  "with_supervisor": 49,
  "takeovers": 9,
  "rescued": 8,
  "turns": 35,
  "llm_calls": 35,
  "wall_s": 706.6,
  "usd": 0.155911,
  "median_wall_s": 66.6,
  "usd_per_takeover": 0.017323,
  "usd_per_episode": 0.003118,
  "usd_in_llm_jsonl": 0.155911,
  "failed_llm_calls": 0,
  "failed_without_takeover": [],
  "takeover_rows": [
   {
    "seed": 103,
    "trigger": "failed",
    "reason": "failed: the gripper closed on nothing",
    "ok": true,
    "stopped_by": "task done",
    "diagnosis": "The gripper closed at the detected cube coordinates but closed on nothing, indicating a small position error between the camera detection and the actual cube location.",
    "turns": 5,
    "wall_s": 71.202,
    "llm_s": 48.262,
    "motion_s": 22.94,
    "usd": 0.021253200000000003,
    "tokens_in": 18914,
    "tokens_out": 17310,
    "model_key": "nemotron_super_vl_nebius"
   },
   {
    "seed": 104,
    "trigger": "failed",
    "reason": "failed: the gripper closed on nothing",
    "ok": true,
    "stopped_by": "task done",
    "diagnosis": "The policy closed the gripper at a slightly inaccurate x/y position (within the 5 mm detection error) and did not re-localize after the miss, so it grasped empty space; it also approached too quickly, triggering too_fast refusals.",
    "turns": 3,
    "wall_s": 41.752,
    "llm_s": 27.752,
    "motion_s": 14.0,
    "usd": 0.010519200000000001,
    "tokens_in": 11127,
    "tokens_out": 7979,
    "model_key": "nemotron_super_vl_nebius"
   },
   {
    "seed": 113,
    "trigger": "failed",
    "reason": "failed: lift refused",
    "ok": true,
    "stopped_by": "task done",
    "diagnosis": "The policy failed at lift because the 0.8 s duration made wrist_roll and elbow_flex exceed their speed limits; the gripper is holding the cube at the grasp position (0.155, 0.030, 0.020).",
    "turns": 2,
    "wall_s": 29.954,
    "llm_s": 20.254,
    "motion_s": 9.7,
    "usd": 0.0066444,
    "tokens_in": 7430,
    "tokens_out": 4906,
    "model_key": "nemotron_super_vl_nebius"
   },
   {
    "seed": 116,
    "trigger": "failed",
    "reason": "failed: the gripper closed on nothing",
    "ok": true,
    "stopped_by": "task done",
    "diagnosis": "The wrist roll on the approach exceeded the 60 deg/s speed limit (74 deg/s needed) and the subsequent grasp closed on nothing because the nominal grasp point missed the cube.",
    "turns": 3,
    "wall_s": 70.557,
    "llm_s": 57.257,
    "motion_s": 13.3,
    "usd": 0.016641,
    "tokens_in": 10533,
    "tokens_out": 14979,
    "model_key": "nemotron_super_vl_nebius"
   },
   {
    "seed": 126,
    "trigger": "failed",
    "reason": "failed: the gripper closed on nothing",
    "ok": true,
    "stopped_by": "task done",
    "diagnosis": "The policy closed the gripper at the uncorrected detection point and missed the cube by a few millimetres, then gave up instead of re-detecting and adjusting.",
    "turns": 4,
    "wall_s": 57.26,
    "llm_s": 44.92,
    "motion_s": 12.34,
    "usd": 0.014749500000000002,
    "tokens_in": 14152,
    "tokens_out": 11671,
    "model_key": "nemotron_super_vl_nebius"
   },
   {
    "seed": 137,
    "trigger": "failed",
    "reason": "failed: the gripper closed on nothing",
    "ok": true,
    "stopped_by": "task done",
    "diagnosis": "The gripper closed on nothing at the detected cube position, leaving the arm at grasp height with an empty closed gripper, so the grasp point was offset from the actual cube.",
    "turns": 4,
    "wall_s": 42.425,
    "llm_s": 28.165,
    "motion_s": 14.26,
    "usd": 0.014033999999999998,
    "tokens_in": 15319,
    "tokens_out": 10487,
    "model_key": "nemotron_super_vl_nebius"
   },
   {
    "seed": 139,
    "trigger": "failed",
    "reason": "failed: the gripper closed on nothing",
    "ok": false,
    "stopped_by": "time limit",
    "diagnosis": "The gripper closed on nothing at the detected cube location (0.180, 0.070, z=0.02), so the grasp point was slightly off the cube; the arm is still there with the gripper shut on empty space.",
    "turns": 6,
    "wall_s": 184.936,
    "llm_s": 163.756,
    "motion_s": 21.18,
    "usd": 0.0328026,
    "tokens_in": 23443,
    "tokens_out": 28633,
    "model_key": "nemotron_super_vl_nebius"
   },
   {
    "seed": 142,
    "trigger": "failed",
    "reason": "failed: the gripper closed on nothing",
    "ok": true,
    "stopped_by": "task done",
    "diagnosis": "The policy closed the gripper at the detected cube position but missed the cube (likely ~5 mm detection error), closing on empty space with the gripper still at grasp height.",
    "turns": 4,
    "wall_s": 141.945,
    "llm_s": 124.465,
    "motion_s": 17.48,
    "usd": 0.025726500000000003,
    "tokens_in": 14826,
    "tokens_out": 23643,
    "model_key": "nemotron_super_vl_nebius"
   },
   {
    "seed": 148,
    "trigger": "failed",
    "reason": "failed: the gripper closed on nothing",
    "ok": true,
    "stopped_by": "task done",
    "diagnosis": "The policy closed the gripper at the detected cube position but missed due to the ~5 mm detection error, closing on empty space instead of the cube.",
    "turns": 4,
    "wall_s": 66.584,
    "llm_s": 54.884,
    "motion_s": 11.7,
    "usd": 0.013540799999999999,
    "tokens_in": 14611,
    "tokens_out": 10175,
    "model_key": "nemotron_super_vl_nebius"
   }
  ]
 },
 "real": {
  "generated_at": "2026-12-02T14:24:26+01:00",
  "task": {
   "name": "pick_place_bowl",
   "text": "Pick up the cube and put it in the bowl.",
   "coder": "Nemotron 3.5 Super VL via Nebius Token Factory (reasoning none)",
   "judge": "Nemotron 3.5 Super VL via Nebius Token Factory"
  },
  "synthesis": {
   "minutes": 1.763230530420939,
   "iterations": 8,
   "sim_runs": 8,
   "real_trials": 0,
   "llm_calls": 8,
   "tokens_in": 39027,
   "tokens_out": 6349,
   "usd": 0.0174222,
   "versions": [
    {
     "version": 1,
     "phase": "correctness",
     "sim_success": 0,
     "sim_total": 10,
     "median_time_s": null,
     "refusals": {
      "too_fast@0": 14,
      "joint_limit@0": 9
     },
     "changes": [
      "look() then detect_cube() to locate the cube from the taught camera pose",
      "refine_cube() for a better grasp estimate, then descend with jaws open at the cube yaw",
      "close the gripper, verify with is_holding(), then lift straight up",
      "transport to the bowl centre at lift height, open the gripper to release",
      "go_home() and confirm with cube_in_bowl(); return \"done\" only on success"
     ],
     "real_success": null,
     "real_total": null,
     "accepted": true,
     "usd": 0.0016437000000000001
    },
    {
     "version": 2,
     "phase": "correctness",
     "sim_success": 9,
     "sim_total": 10,
     "median_time_s": 15.42,
     "refusals": {
      "too_fast@0": 15
     },
     "changes": [
      "Reduced lift_z from 0.15 to 0.10 m to stay within joint limits while clearing the cube",
      "Increased all segment durations to avoid too_fast refusals (approach 2.0 s, descend 1.5 s, lift 1.5 s, transport 2.0 s)",
      "Kept the same detect → approach → grasp → lift → transport → release → home sequence"
     ],
     "real_success": null,
     "real_total": null,
     "accepted": true,
     "usd": 0.0021158999999999996
    },
    {
     "version": 3,
     "phase": "correctness",
     "sim_success": 9,
     "sim_total": 10,
     "median_time_s": 15.92,
     "refusals": {
      "too_fast@0": 15
     },
     "changes": [
      "Increased t_descend from 1.5 to 2.0 s to eliminate too_fast refusals on the grasp descent",
      "Kept lift_z at 0.10 m to stay within joint limits",
      "Kept all other durations generous to avoid too_fast refusals"
     ],
     "real_success": null,
     "real_total": null,
     "accepted": true,
     "usd": 0.0024591
    },
    {
     "version": 4,
     "phase": "correctness",
     "sim_success": 9,
     "sim_total": 10,
     "median_time_s": 16.92,
     "refusals": {
      "too_fast@0": 15
     },
     "changes": [
      "Increased t_descend from 2.0 to 3.0 s to eliminate too_fast refusals on the grasp descent",
      "Kept lift_z at 0.10 m to stay within joint limits",
      "Kept all other durations generous to avoid too_fast refusals"
     ],
     "real_success": null,
     "real_total": null,
     "accepted": true,
     "usd": 0.0024222
    },
    {
     "version": 5,
     "phase": "speed",
     "sim_success": 0,
     "sim_total": 10,
     "median_time_s": null,
     "refusals": {
      "too_fast@0": 24
     },
     "changes": [
      "Merged approach and descend into one waypoint (hover→grasp) to save time",
      "Merged lift and transport into one waypoint (lift→bowl) to save time",
      "Reduced all t_arrive values to the minimum that avoids too_fast refusals",
      "Lowered hover_z to 0.04 m to shorten travel distance",
      "Open gripper during final descent over the bowl (grip=0 at bowl waypoint)"
     ],
     "real_success": null,
     "real_total": null,
     "accepted": false,
     "usd": 0.0022161
    },
    {
     "version": 6,
     "phase": "speed",
     "sim_success": 9,
     "sim_total": 10,
     "median_time_s": 13.82,
     "refusals": {
      "too_fast@0": 28
     },
     "changes": [
      "Reduced t_approach from 2.0 to 1.5 s",
      "Reduced t_descend from 1.5 to 1.0 s",
      "Reduced t_lift from 1.5 to 1.0 s",
      "Reduced t_transport from 2.0 to 1.5 s",
      "Kept the same waypoint structure as the accepted base policy"
     ],
     "real_success": null,
     "real_total": null,
     "accepted": true,
     "usd": 0.002217
    },
    {
     "version": 7,
     "phase": "speed",
     "sim_success": 0,
     "sim_total": 10,
     "median_time_s": null,
     "refusals": {
      "too_fast@0": 24
     },
     "changes": [
      "Merged approach and descend into one waypoint (hover→grasp) to save time",
      "Merged lift and transport into one waypoint (lift→bowl) to save time",
      "Reduced all t_arrive values to the minimum that avoids too_fast refusals",
      "Lowered hover_z to 0.04 m to shorten travel distance",
      "Open gripper during final descent over the bowl (grip=0 at bowl waypoint)"
     ],
     "real_success": null,
     "real_total": null,
     "accepted": false,
     "usd": 0.0021456
    },
    {
     "version": 8,
     "phase": "speed",
     "sim_success": 9,
     "sim_total": 10,
     "median_time_s": 13.22,
     "refusals": {
      "too_fast@0": 39
     },
     "changes": [
      "Reduced t_approach from 1.5 to 1.2 s",
      "Reduced t_descend from 1.0 to 0.8 s",
      "Reduced t_lift from 1.0 to 0.8 s",
      "Reduced t_transport from 1.5 to 1.2 s"
     ],
     "real_success": null,
     "real_total": null,
     "accepted": true,
     "usd": 0.0022026
    }
   ]
  },
  "policy": {
   "path": "runs/20261202-120222-pick_place_bowl/policy_final.py",
   "sim_success": 9,
   "sim_total": 10,
   "real_success": 3,
   "real_total": 6,
   "median_time_s": 13.22,
   "first_time_s": 15.42,
   "floor_s": null,
   "llm_calls": 0,
   "usd_per_episode": 0.0
  },
  "agent": {
   "model_key": "nemotron_super_vl_nebius",
   "backend": "sim",
   "episodes": 10,
   "successes": 6,
   "median_wall_s": 75.444,
   "median_llm_s": 54.144000000000005,
   "median_motion_s": 20.939999999999998,
   "calls_per_episode": 6.9,
   "tokens_in_per_episode": 17886.8,
   "tokens_out_per_episode": 30226.7,
   "usd_per_episode": 0.03257007
  },
  "compare": {
   "speedup": 5.706807866868381,
   "breakeven_episodes_time": 2.0,
   "breakeven_episodes_usd": 1.0,
   "cost_per_1000_agent": 32.57007,
   "cost_per_1000_caap": 0.0174222,
   "projection": [
    {
     "label": "same token counts at Claude Sonnet 5.5 list price (projection)",
     "model_key": "claude_sonnet",
     "price_in": 2.0,
     "price_out": 10.0,
     "usd_per_episode": 0.33804059999999997,
     "usd_per_1000": 338.0406,
     "projection": true
    }
   ]
  },
  "models": [
   {
    "key": "nemotron_super_vl_nebius:none",
    "id": "nemotron_super_vl_nebius:none",
    "provider": "",
    "open_weights": false,
    "role": "coder",
    "price_in": null,
    "price_out": null
   },
   {
    "key": "nemotron_super_vl_nebius",
    "id": "nvidia/Nemotron-3.5-Super-VL",
    "provider": "nebius",
    "open_weights": true,
    "role": "agent",
    "price_in": 0.3,
    "price_out": 0.9
   }
  ],
  "supervisor": null
 }
};
