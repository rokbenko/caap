# CaaP (Code as a Policy)

Goal: an LLM writes, tests and revises one Python policy for an SO-101 arm; the final policy runs
with ZERO LLM calls. Default coder and judge: Nemotron 3.5 Super VL on Nebius Token Factory. When a
finished policy cannot complete an episode, a supervisor (the same model by default) may take over. A
rescue never counts as a success of the policy (`docs/CONTRACTS.md`, Supervisor contract).

## Rules for every session
- Shared interfaces are frozen: `caap/types.py`, `events.py`, `records.py`, `backend_base.py`,
  `skills.py` (signatures and docstrings), `report_schema.py`, `docs/CONTRACTS.md`. Never change them
  without telling the main session (M). Read `docs/CONTRACTS.md` first.
- **Agents never touch hardware.** Do not run `caap robot ...` or `caap real ...`, and never open the
  serial port or the camera. Test with the sim backend or mocks. Only the human operator runs hardware.
- Safety: hardware moves only through `caap/safety.py` (limits, 10 degree per-tick cap, e-stop,
  watchdogs). Real runs default to `--speed-scale 0.5` and refuse a policy hash not validated in sim
  (exit 3). Run LLM-written code only inside the sandbox. A supervisor moves the real arm only after
  a person pressed a key for that takeover, and never after an emergency stop.
- Windows 11, PowerShell. No fork, resource, signal.alarm, multiprocessing, sockets for RPC, or
  `python -I`. Use pathlib, UTF-8 and LF. Lazy-import `lerobot` and `cv2`.
- Run Python from your worktree root with the shared venv (path in CLAUDE.local.md or your brief), as
  `python -m caap ...` and `python -m pytest`, so your worktree's package wins.
- Output: library code never prints. Emit events (`caap/events.py`); `caap/ui` renders them. Colours
  and icons live only in `caap/ui/theme.py`. Every command supports `--json` and `--ui plain`. No
  emoji with variation selectors (they misalign on Windows).
- Units: metres, degrees, seconds. MuJoCo radians only inside `backend_sim.py`.
- Never invent numbers: every figure in the README, site, slides or form comes from `caap report`.
- `cli.py` stays thin; each session owns its `caap/commands/*.py`. Do not touch another session's files.
- `python -m pytest -q` stays green. Commit after every green acceptance command.
