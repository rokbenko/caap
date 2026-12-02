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
- **Every command ends at the rest pose** (folded), where the adapter lets go of the servos. After
  an e-stop it stays stiff where it stopped; support it with one hand before the next command,
  because connecting relaxes the servos for a moment.
- Defaults: speed scale 0.5 (60 deg/s at most), joints stay 5 deg inside the calibrated travel.

## First-contact checklist (in this order; stop at the first surprise)

1. **Power on, arm folded at rest, table clear.** `caap doctor` (port and calibration rows).
2. **`caap robot status`**. Read-only: it writes nothing and does not touch torque. Expect
   `Status OK`, six joints inside their travel, temperatures under 60, `torque: off` if the last
   session ended at rest, `rest pose: recorded`. Look at `bus call p50`: under 8 ms is good.
3. **`caap robot jog --joint shoulder_pan --delta 3`**, press Enter. Expect: the arm stiffens, the
   base turns 3 degrees over about a second (note which way), then the arm returns to rest.
   If the bus cannot do 50 Hz, connect prints the real control rate (the measured tick, `dt`).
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

If something is off: `caap robot status` again; kill stray Python that holds the port
(`scripts\killpy.ps1`); check `CAAP_ROBOT_PORT` against Device Manager (the COM number changes on replug).

## After an e-stop or a crash

The arm may be stiff mid-air. Hold it with one hand, run `caap robot status`, then
`caap robot jog --joint shoulder_pan --delta 3` (it ends by folding to rest), or cut power.

## Not built yet (next milestone)

`caap robot look`, `caap calib bg`, `caap calib spots`, `caap real run`.
