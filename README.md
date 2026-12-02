# CaaP: Code as a Policy

**An LLM writes, tests and fixes one Python policy for a robot arm. The final policy runs with zero LLM calls.**

*Nemotron-first, LLM-agnostic. Default model: NVIDIA Nemotron 3.5 Super VL on Nebius Token Factory.*

Built live at Accel AI Innovate: Berlin (2 Dec 2026) for an SO-101 arm with an arm-mounted camera.
The git log is the provenance: the first commit is from the hackathon day.

## The idea

Programming a robot cell by hand is slow. Letting an LLM steer the arm live is slow in a different
way: every move waits for a model call, every attempt costs tokens, and the behaviour differs from
run to run. CaaP uses the model once, as an author:

```text
   task sentence + the skill API (its docstrings are the prompt)
                         |
                         v
        LLM writes policy_vN.py --> static allow-list check --> 10 simulated rollouts
              ^                          | rejected               | fewer than 9 of 10
              |                          v                        v
              +--- feedback: refusals, failures, keyframe images, lessons ---+
                                         | 9 of 10 or better
                                         v
        real-arm trials: you reset the cube, press r, then y or n
        (before and after camera images go to the coder; a revision must pass sim again first)
                                         |
                                         v
        speed phase: a faster candidate must still pass 10 of 10 in sim, then survive the arm
                                         |
                                         v
        policy_final.py: plain Python, no network, no model, no tokens
```

The policy is code a person can read, review and diff. The same file runs the next thousand
episodes at the cost of motion time only.

## Safety and responsible design

- **Sandbox.** Generated code is checked against an allow-list before it runs (`caap/sandbox.py`: no
  `while`, no dunder access, no imports except `math`, no string `.format`, no classes) and runs in a
  separate process with a timeout and a hard kill (`caap/policy_host.py`). It can only call the
  `Skills` API.
- **Every motion is validated.** `plan()` refuses a motion that is too fast or leaves the joint range,
  and names the reason and the step, so the model repairs it instead of the arm testing it.
- **Sim gate.** `caap real run` refuses a policy whose text has not passed the simulator (exit 3).
- **A safety layer in front of the arm** (`caap/safety.py`, on top of the quackd LeRobot adapter):
  keyboard e-stop (Esc or Space, polled every control tick) that holds the pose, joint limits 5 degrees
  inside the calibrated travel, a per-tick step cap, a tracking-error watchdog, an episode timeout, a
  pause on a stale camera frame, and Ctrl-C that returns to the rest pose. Real runs default to half
  speed. Torque is released only at the recorded rest pose.
- **A human resets every real trial** and gives the verdict. `--yes` skips the start prompt, never the
  reset key.
- **Deterministic and auditable.** The final policy makes no model calls. Failures are reported, not
  hidden: every run writes `events.jsonl`, `llm.jsonl` and `episodes.jsonl`.
- **Disclosure.** Models and tools are listed under Credits. Closed models are never the default path.

## Models

| Role | Default | Why |
|---|---|---|
| Coder | `nvidia/Nemotron-3.5-Super-VL` on Nebius Token Factory | writes and revises the policy; takes images; $0.30 in / $0.90 out per 1M tokens |
| Judge | same model, vision | reads the before and after images of a real trial; advisory, the operator decides |
| Fast | `nvidia/Nemotron-3_5-Lightning` | cheap helper role |
| Others | any entry in `config/models.yaml` | `caap run --coder <key>`; no silent fallback when you pick one |

Reasoning effort is configurable per role. Every call is priced and logged to `llm.jsonl`.

## Quickstart (simulation, no robot)

Python 3.12 or newer. The simulator runs anywhere; the real-arm path is built and tested on Windows 11.

```text
uv venv -p 3.12
uv pip install -e ".[dev]"
copy .env.example .env          # then add NEBIUS_API_KEY (never commit .env)

caap doctor                                  # Python, packages, keys, endpoint
caap ping --role coder                       # one call: model, latency, tokens, cost
caap sim run policies/seed_policy.py         # the hand-written baseline policy over 10 seeds
caap run --task pick_place_bowl --sim-only   # the loop: write, test, revise
caap report --md --json-report               # REPORT.md and report.json for the latest run
```

Offline smoke test with no key: `caap run --sim-only --coder stub --phases correctness`.

## Real arm (SO-101 follower, one USB camera on the arm)

```text
uv pip install -e ".[real]"
caap robot status                 # read-only
caap robot teach --name home      # then look, bowl, check
caap robot look                   # moves to LOOK, saves one frame, says how bright it is
caap calib fixed                  # one taped cube spot, no vision needed
caap real run policies/seed_policy.py --trials 2 --speed-scale 0.5
caap run --task pick_place_bowl   # the full loop, with real trials
```

The operator guide, with the order of the first-contact checks and the e-stop tests, is
[docs/OPERATOR.md](docs/OPERATOR.md). Agents and tests never touch the hardware; only the person at
the table runs `caap robot ...` and `caap real ...`.

## Results

Every number comes from `caap report` and is written to `REPORT.md` and `report.json` next to the run
that produced it. Nothing in this README is typed by hand.

## Repository map

| Path | What |
|---|---|
| `caap/orchestrator.py` | the loop: correctness, real adaptation, speed |
| `caap/skills.py`, `caap/types.py` | the skill API the policy sees (docstrings are the prompt) |
| `caap/sandbox.py`, `caap/policy_host.py` | allow-list check and the sandboxed process |
| `caap/backend_sim.py`, `caap/kinematics.py`, `assets/` | MuJoCo SO-101 scene, servo-lag model, noisy camera detection |
| `caap/backend_real.py`, `caap/safety.py`, `caap/real_runner.py` | real arm through the quackd adapter, safety layer, trial runner |
| `caap/llm.py`, `caap/prompts.py`, `caap/judge.py` | provider-agnostic LLM layer (OpenAI-compatible), prompts, vision judge |
| `caap/events.py`, `caap/ui/` | one event stream; Rich renderer, plain renderer, JSON lines |
| `caap/report.py`, `caap/report_schema.py` | `report.json` and `REPORT.md` |
| `config/` | models, SO-101 limits, taught poses, camera, the task |
| `policies/seed_policy.py` | the hand-written baseline policy |
| `docs/CONTRACTS.md`, `docs/OPERATOR.md` | frozen interfaces; the operator guide |

## Credits and provenance

- Design ideas from Apple's AMP1 ("On Agentic Manipulation Policies", arXiv 2611.09892): timed min-jerk
  waypoints with refusals, images to the coder, a recovery skill, a notes file, reasoning effort as a
  dial. **No Apple code is included.**
- Poke & Wiggle's "agentic robotics" skills harness, Code as Policies, and CaP-X for the code-as-policy framing.
- [LeRobot](https://github.com/huggingface/lerobot) (Apache-2.0) drives the SO-101.
- The author's own [quackd](https://github.com/rokbenko/quackd) LeRobot adapter (rest pose, torque
  handling) is reused through the `quackd-lerobot` package, pinned at 0.34.0. It is a dependency that
  predates the hackathon.
- [MuJoCo Menagerie](https://github.com/google-deepmind/mujoco_menagerie) `robotstudio_so101` (Apache-2.0)
  is the simulated arm.
- Built with Claude Code as the developer tool. Models used by the product are listed under Models
  and in the results.

## Roadmap

- Evaluate on RoboLab-120 (Franka, Isaac Lab) with a held-out-seed protocol. The public leaderboard
  currently pauses submissions.
- More tasks (a new task is a new YAML) and more LeRobot arms.

## License

Apache-2.0.
