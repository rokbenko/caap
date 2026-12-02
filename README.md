# CaaP: Code as a Policy

**Nemotron-first, LLM-agnostic.** An LLM writes, tests and revises one Python policy for a robot arm. The final policy runs with **zero LLM calls**.

*Powered by NVIDIA Nemotron on Nebius Token Factory.*

> Status: built live at Accel AI Innovate Berlin (2 Dec 2026). This README is a stub that the build fills in.

## Idea

1. Write the policy: an LLM produces one Python file over a small, safe skill API for an SO-101 arm.
2. Check it: static allow-list check, then 10 simulated rollouts in MuJoCo.
3. Test it for real: a trial on the arm with camera feedback; the LLM revises.
4. Speed it up: shorter durations and merged waypoints, each candidate re-validated in sim.
5. Run it forever with no LLM in the loop.

## Quickstart

```text
uv venv -p 3.12 && uv pip install -e ".[dev]"
caap --help
```

## Credits and provenance

- Design ideas from Apple's AMP1 ("On Agentic Manipulation Policies", arXiv 2611.09892): timed min-jerk waypoints with refusals, images to the coder, a recovery skill, a notes file, reasoning effort as a dial. **No Apple code is included.**
- Poke & Wiggle's "agentic robotics" skills harness, Code as Policies, and CaP-X for the code-as-policy framing.
- [LeRobot](https://github.com/huggingface/lerobot) (Apache-2.0) drives the SO-101.
- [MuJoCo Menagerie](https://github.com/google-deepmind/mujoco_menagerie) `robotstudio_so101` (Apache-2.0) is the simulated arm.
- Built with Claude Code as the developer tool. Models used by the product are listed in the results.

## Roadmap

- Evaluate on RoboLab-120 (Franka, Isaac Lab) with a held-out-seed protocol. The public leaderboard currently pauses submissions.
- More tasks (a new task is a new YAML) and more LeRobot arms.

## License

Apache-2.0.
