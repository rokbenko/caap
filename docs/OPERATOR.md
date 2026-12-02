# Operator guide: first contact with the arm

For the human at the arm. Agents never run these commands. Every command goes through quackd's
LeRobot adapter and `caap/safety.py`; the arm is `arm-01` on the port in `CAAP_ROBOT_PORT`
(default: the address in `~/.quackd/robots.json`, COM3).

## Rules of the table

- **One program per arm.** Close quackd, LeRobot and any other `caap` before you start. The OS
  gives the port to one process; a second one gets "could not connect" (exit 5).
- **E-stop = Esc or Space** (works from any window, polled every control tick). It **holds** the
  pose and ends the command (exit 3). It never limps the arm. **The power switch is the real
  emergency stop: keep a hand on it.** Space also trips it while you type: that is on purpose.
- **Ctrl-C** holds, returns to the rest pose at reduced speed, exits 130. A second Ctrl-C only holds.
- **Connecting stiffens the arm** (LeRobot switches torque off and on while it configures the servos).
  Keep a hand under the arm when it is not at rest. The first thing the software does is hold the
  present position; nothing moves until you ask.
- **Every command ends at the rest pose** (folded), where the adapter lets go of the servos. If the jaws are
  close to the table the arm first goes up to HOME (or LOOK), because the direct fold would dip. After
  an e-stop it stays stiff where it stopped; support it with one hand before the next command,
  because connecting relaxes the servos for a moment.
- **Commands that move the arm need a terminal.** Without one (a pipe, a script) they refuse, exit 3,
  before anything connects; `--yes` is the owner's explicit opt-in. Read-only `robot status` and
  `caap doctor` need no terminal and never move the arm.
- Defaults: speed scale 0.5 (60 deg/s at most), joints stay 5 deg inside the calibrated travel.

## First-contact checklist (in this order; stop at the first surprise)

1. **Power on, arm folded at rest, table clear.** `caap doctor`: the "Robot and camera" rows are
   read-only (the port is opened for an instant and closed, the camera for a second; the arm is
   never connected): adapter pin, serial port present and free, registry entry, calibration file,
   taught poses, kinematics, the camera frame (size, fps, not black), which detector is active and
   why, and whether the empty-bowl frame exists. Fix every `fail` before going on.
2. **`caap robot status`**. Read-only: it writes nothing and does not touch torque. Expect
   `Status OK`, six joints inside their travel, temperatures under 60, `torque: off` if the last
   session ended at rest, `rest pose: recorded`, and a line like `tcp x=13.5 y=0.9 z=-0.9 cm (x forward,
   y left, z up of the base)`: the jaw pocket from forward kinematics, so you can hold a ruler to it
   (`robot teach` prints it too: when ready, on `p` and on save). The bus lines give the
   position-read time and the control tick: `dt = 20 ms (50 Hz reachable)` is what the simulation
   assumes; a slower bus says "NOT 50 Hz" and every motion then takes proportionally longer.
3. **`caap robot jog --joint shoulder_pan --delta 3`**, press Enter. Expect: the arm stiffens, the
   base turns 3 degrees over about a second, then the arm returns to rest. **A positive pan jog must
   turn the arm clockwise seen from above (towards its right, where y is negative). That is correct,
   change nothing. If it turns counter-clockwise, STOP and report it: then, and only then, the sign in
   `config/so101.yaml` (`sim_real_map.shoulder_pan.sign`) is wrong for this arm.**
   Connect prints the measured control tick.
4. **E-stop test:** `caap robot jog --joint shoulder_pan --delta 10 --duration 6`, press **Space**
   halfway. Expect: motion stops at once, `E-STOP pressed`, exit 3, the arm stays stiff. Repeat with
   **Esc**. Then `caap robot jog --joint shoulder_pan --delta 10 --duration 6` and press **Ctrl-C**:
   it holds, goes to rest, exits 130.
5. **Teach the four poses by keyboard** (torque stays on; Enter saves to `config/poses.yaml`):
   `caap robot teach --name home`, then `look` (camera looks straight down at the spawn box, about
   25-30 cm up, gripper open), `bowl` (gripper above the bowl), `check` (camera looks into the bowl).
   Keys: `1-6` joint, `+`/`-` jog, `[` `]` step size, `h l b c` go to a taught pose, `p` print, Enter
   save, `q` quit. Jog with a big step (10) first, then 2 or 1. A warning says when the safe limit
   stops a joint.
6. **`caap robot home`**: Enter to move, then Enter to return to rest. Check that HOME is where
   you meant. Repeat for the others with `caap robot teach --name X` then `h l b c` inside teach.
7. **`caap robot look`**: goes to LOOK, takes one picture, saves it under `runs/frames/` and prints
   its size and mean brightness. Open the JPEG: the spawn box and the bowl must be in view and the
   image must not be black (a black frame exits 1: wrong `CAAP_CAMERA`, a lens cap, or the camera
   is still starting). The size should be 1280x720. `caap robot look --annotate` also saves
   `look-<stamp>-annotated.jpg`: yellow is the spawn region, green the cube the detector found (with
   its table position), magenta the taught fixed spot. `--pose check --annotate` shows the bowl region
   (cyan), the pixels that changed against the empty bowl (red) and the verdict.

If something is off: `caap robot status` again; kill stray Python that holds the port
(`scripts\killpy.ps1`); check `CAAP_ROBOT_PORT` against Device Manager (the COM number changes on replug).

## The floor rung: one taped spot, no vision (`caap calib fixed`)

The fastest road to a first pick and place. After HOME, LOOK, BOWL and CHECK are taught:

1. Tape one spot on the table inside the camera's view at LOOK. Put the cube on it.
2. `caap calib fixed`. Press `l` to go to LOOK, then jog the open jaws down and in until the cube
   sits between them, jaw tips at the cube's height (about 1.5 cm). Enter records it. If the jaws are
   more than 5 cm up it asks for a second Enter. It writes `fixed_cube_xy` (forward kinematics of the
   jaw pocket) into `config/camera.yaml`; edit `fixed_cube_yaw_deg` there if you place the cube turned.
3. **RULER CHECK (do not skip).** With the cube still on the tape, measure its forward distance and
   its sideways distance from the arm's base axis (the centre of the base). They must agree with the
   printed `x` and `y` within 1.5 cm, and the printed height `z` must be about 1.5 cm at the cube.
   If not, STOP and report: the kinematics model does not match this arm yet.
4. `caap robot status` now says `perception: fixed spot (no vision)`: at the LOOK pose `detect_cube()`
   returns that spot with confidence 0.5. Put the cube back on the tape before every trial.
5. The trial runner refuses to start unless HOME, LOOK, BOWL and CHECK are taught (the simulation
   default poses would be an arbitrary move on the real arm) and takes the bowl position from the
   taught BOWL pose, not from the simulation default in the config.

## The vision rung: `caap calib bg`, then `caap calib spots`

1. **`caap calib bg`**: take the cube away, empty the bowl, keep hands and tools out of view. The arm
   goes to LOOK and takes 5 pictures, then to CHECK and takes 5 of the empty bowl (median of each).
   It writes `config/calib/background.png`, `config/calib/bowl_empty.png` and the keys `background`,
   `roi`, `bowl_background`, `bowl_roi`, `bowl_min_fraction` in `config/camera.yaml`. A black or stale
   frame is refused. Run it again whenever the lighting, the camera or the poses change (and at
   15:00). Open `config/camera.yaml`: `bowl_roi` is the middle 70 percent of the frame; fit it to the
   bowl with `--bowl-roi u0,v0,u1,v1` if the bowl is much smaller.
2. **`caap calib spots`** (needs `calib bg`): five times, put the cube on a taped spot (spread over
   the whole spawn box: the four corners and one off the middle, never three in a line), hands clear,
   press Enter: the camera finds the cube, then jog the OPEN jaws onto the cube and press Enter. It
   fits the pixel -> table map and prints the leave-one-out error per spot. **Above 8 mm it refuses
   to save** and names the likeliest spot: redo it (do not push the cube while the jaws go round it).
   The map is stored as `homography` (an affine map with the last row 0 0 1; `--model homography
   --spots 6` allows a projective one).
3. `caap robot status` then says `perception: vision (affine, leave-one-out max N mm over 5 spots)`
   and why. Until BOTH `calib bg` and `calib spots` exist the status says `fixed spot (no vision)`
   and lists what is missing: a half-calibrated vision never replaces the fixed spot.
4. The bowl check: with the empty-bowl frame stored, `cube_in_bowl()` looks at the bowl at the CHECK
   pose and compares it with that frame. Without it the answer is inferred from the grip history (held,
   then released over the taught BOWL) and a notice says so. Your y/n at the end of each trial counts.

## When a trial fails: the supervisor (`s`)

After a failed trial of `caap real run` the arm holds where it stopped, and the terminal asks for one key:

- `s`: the **supervisor** continues from this pose. By default it is Nemotron 3.5 Super VL. It reads the policy
  and its error, looks through the camera, thinks for 10 to 90 seconds, then moves the arm for a few seconds,
  and so on, for at most 8 turns or 3 minutes.
- `n`: no model moves anything. The trial counts as failed and the run goes on.
- `q`: the trial counts as failed and the run ends.
- `y`: only offered when the policy said `done` but the bowl check says no, and you can see the cube in the bowl.

**Its code was written a moment ago and has never been in the simulator.** It passes the same allow-list, the
same motion checks and the same safety layer as every policy, at half speed at most. You are the missing gate:

- Before you press `s`: hands clear, nothing in the way, one hand at the power switch.
- A long pause is the model thinking. The arm is stiff and can move at any moment.
- Esc or Space stops it as always, in a pause too. After that nobody continues, and the run ends.
- Do not press `s` if the arm hit something, if a servo is hot, or if you do not understand what happened.

After an e-stop, Ctrl-C or a watchdog stop you are never asked and the run ends. One exception: a policy that
used up its time (40 s). There `s` continues, and `n` or `q` ends the run with the arm held where it is.

When the takeover is over you are asked whether the cube is in the bowl. That answer is about the supervisor. The
policy's own trial stays failed. Every takeover is one line in `supervisor.jsonl` in the run folder, with what the
model said, its code, its time and its price. `--supervisor <model key>` picks another model,
`--supervisor-turns` and `--supervisor-seconds` set the limits, `--supervisor none` switches it off. `caap run`
(the loop that writes the policy) never uses it, because there a failure is what the model learns from.

## After an e-stop or a crash

The arm may be stiff mid-air. Hold it with one hand, run `caap robot status`, then
`caap robot jog --joint shoulder_pan --delta 3` (it ends by folding to rest), or cut power.
