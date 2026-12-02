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
| `caap/report_schema.py` | `ReportData`: the single source of truth for README, site, slides, playground and the submission text |
| `caap/paths.py`, `caap/exitcodes.py` | repo-relative paths; exit codes |
| `config/*.yaml` | `models.yaml`, `so101.yaml`, `poses.yaml`, `task_pick_place.yaml`, `camera.yaml` (keys frozen, values refined on the day) |
| `fixtures/sample_report.json` | Illustrative report for layout work. Never shown as a result. |

## Policy contract

A policy file holds `PARAMS` (a dict of numbers) and `def run(s) -> str` returning `"done"` or
`"failed: <reason>"`. Only `import math` is allowed; no `while`, no dunders, no `exec`/`eval`/`open`.
`s` is a `Skills` proxy: calls go over a pipe to the parent process. Units are metres, degrees and
seconds; base frame x forward, y left, z up; gripper 0 closed .. 100 open.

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
