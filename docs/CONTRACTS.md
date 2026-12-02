# CaaP contracts

Frozen at 09:xx on 2 Dec 2026 by the main session (M). Add freely, never rename or remove. If you
need a change, ask M; do not edit another session's files.

## Shared modules (M owns)

| File | Purpose |
|---|---|
| `caap/types.py` | `JOINTS`, `Arm`, `Detection`, `PlanResult`, `HostResult`, `SceneInfo`, `LLMResult`, `LLMClient`, `SafetyStop` |
| `caap/events.py` | Event dataclasses, `EventBus` (one dispatcher thread), `JsonlWriter`, `read_events`. **Library code never prints; it publishes events.** |
| `caap/records.py` | `EpisodeRecord` (policy or agent episode), `LLMRecord` (one `llm.jsonl` line), `append_jsonl`, `read_jsonl` |
| `caap/backend_base.py` | `RobotBackend` protocol: `reset, get_joints, set_joints (blocks one tick), now, capture, detect_cube, cube_in_bowl, is_holding, status, close` |
| `caap/skills.py` | `Skills` signatures and docstrings (the docstrings ARE the prompt), `SKILL_NAMES`, `skills_docs()` |
| `caap/supervisor_types.py` | `Supervisor` protocol, `SupervisorCase`, `SupervisorResult`, `needs_supervisor()`, `supervise()`. See below |
| `caap/report_schema.py` | `ReportData`: the single source of truth for README, site, slides, playground and the submission text |
| `caap/paths.py`, `caap/exitcodes.py` | repo-relative paths; exit codes |
| `config/*.yaml` | `models.yaml`, `so101.yaml`, `poses.yaml`, `task_pick_place.yaml`, `camera.yaml` (keys frozen, values refined on the day) |
| `fixtures/sample_report.json` | Illustrative report for layout work. Never shown as a result. |

## Policy contract

A policy file holds `PARAMS` (a dict of numbers) and `def run(s) -> str` returning `"done"` or
`"failed: <reason>"`. Only `import math` is allowed; no `while`, no dunders, no `exec`/`eval`/`open`.
`s` is a `Skills` proxy: calls go over a pipe to the parent process. Units are metres, degrees and
seconds; base frame x forward, y left, z up; gripper 0 closed .. 100 open.

## Supervisor contract

A frozen policy runs alone. When it cannot finish an episode, a supervisor may continue the SAME episode
from where the arm is. `needs_supervisor(result, env_ok)` names the reason:

| Trigger | When |
|---|---|
| `failed` | the policy returned `failed: <reason>`, or nothing |
| `error` | it raised, or the sandbox died |
| `stuck` | it ran out of time |
| `wrong_result` | it returned `done`, and the environment says the task is not done |

A supervisor is any object with a `name` and `take_over(case) -> SupervisorResult`. `case` holds the task
text, the policy source, the trigger and its reason, the host result (log, marks, refusals, error), fresh
`Skills`, the backend (pictures, and `set_joints()` behind the safety layer for a VLA), a factory for the
code sandbox, the environment's verdict and the limits (8 turns, 180 s by default). The spec on the command
line is `auto` (the `supervisor` role of `config/models.yaml`), a model key, `package.module:factory`, or
`none`.

Rules every caller keeps:

- `EpisodeRecord.success` is the verdict on the policy alone. The rescue is stored next to it in
  `EpisodeRecord.supervisor`, and `EpisodeRecord.rescued` is derived from it. Reports never mix the two.
- The environment decides whether the task is done, never the supervisor.
- Nobody continues after an emergency stop, Ctrl-C or any other safety stop. A timeout is the one exception,
  because there the arm is fine and the clock ran out.
- On the real arm a person presses a key before every takeover. `--yes` does not skip it.
- `caap run` never uses a supervisor: the coder has to see the failures of its own policy.
- The simulation gate is measured on the policy alone.

## Run directory (`runs/<YYYYmmdd-HHMMSS>/`)

`policy_vN.py`, `feedback_vN.json`, `events.jsonl` (every event), `llm.jsonl` (`LLMRecord`s),
`episodes.jsonl` (`EpisodeRecord`s), `report.json` (`ReportData`), `REPORT.md`, `terminal.svg` and
`terminal.html` (Rich console recordings), `images/`.

## CLI surface (flags frozen; bodies owned per session)

| Command | Owner | Module |
|---|---|---|
| `doctor`, `ping` | S1 llm | `commands/setup_cmds.py` |
| `baseline agent`, `bench` | S1 llm | `commands/agent_cmds.py` |
| `sim run` | S2 sim | `commands/sim_cmds.py` |
| `robot status\|home\|jog\|look\|freedrive`, `calib bg\|cam`, `real run` | S3 robot | `commands/robot_cmds.py` |
| `run` | M main | `commands/loop_cmds.py` |
| `report`, `site build`, `ui demo` | S5 web | `commands/report_cmds.py`, `commands/ui_cmds.py` |

Only M edits `caap/cli.py` and `caap/commands/__init__.py`.

## Hardware rule

Only one process may open the serial port or the camera. Agents and tests use the sim backend or a
fake. Nobody except the human operator runs `caap robot ...` or `caap real ...`.
