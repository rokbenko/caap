# Runbook: from a taught arm to the submission

For the human at the table. Commands run in `D:\Development\caap` with the venv active
(`D:\venv\caap\Scripts\Activate.ps1`). Agents never run `caap robot ...`, `caap real ...` or
`caap baseline agent --backend real`. Code freeze 14:00, submit by 14:50.

## 0. The model answers

```text
caap ping --role coder        # model, latency, tokens, cost. HTTP 402 = the Nebius account has no credit
caap ping --role judge
```

Until Token Factory answers, add `--coder claude_sonnet` to the loop commands below. Say so in the
write-up: the result then belongs to Claude Sonnet 5.5, not to Nemotron.

## 1. Arm bring-up (stop at the first surprise)

Follow [OPERATOR.md](OPERATOR.md): doctor, status, jog and the e-stop tests, teach home / look / bowl /
check, `caap robot look`, `caap calib fixed`. Measure your real cube and bowl and put the numbers in
`config/task_pick_place.yaml` (`objects:`): the simulator reads the same file.

## 2. The hand-written baseline policy on the arm

```text
caap sim run policies/seed_policy.py --speed-scale 0.5     # marks the policy as sim-validated
caap real run policies/seed_policy.py --trials 2 --speed-scale 0.5
```

Per trial: reset the cube on the tape, press `r`, watch, then `y` / `n` (Enter accepts the automatic
check). Esc or Space is the e-stop; keep a hand on the power switch.

If `caap robot status` says the control tick is slower than 30 ms (it prints the bus timing), every
motion takes longer than in the simulation: raise `watchdogs.episode_timeout_s` from 40 to 60 in
`config/so101.yaml` before you run, or an honest slow episode is cut off at 40 s.

## 3. The loop

The coder is `nemotron_super_vl_nebius:none`: Nemotron 3.5 Super VL with reasoning off. Measured on
Token Factory today: one call takes 3 to 5 seconds, a whole simulation loop about a minute. With the
default `low` reasoning one call took about 85 seconds (10k reasoning tokens) and a whole loop over 10
minutes, with no better policy. Leave `:none` on; `:low` is the slow, expensive control row.

Simulation only (no arm, safe to run in a second terminal while you do other things):

```text
caap run --task pick_place_bowl --sim-only --coder nemotron_super_vl_nebius:none --max-iters 8 --speed-iters 4 --budget-usd 3
```

The full loop with real trials (you reset and judge each trial):

```text
caap run --task pick_place_bowl --coder nemotron_super_vl_nebius:none --phases correctness,real,speed --real-trials 5 --speed-iters 4 --budget-usd 5 --speed-scale 0.5
```

If a call fails with HTTP 529 "System is overloaded" (shared hackathon capacity), the run retries it up
to six times by itself; start the command again if it still gives up.

The run directory (`runs\<time>-pick_place_bowl\`) holds `policy_vN.py`, `policy_final.py`,
`events.jsonl`, `llm.jsonl`, `episodes.jsonl`, `run_summary.json`. The lessons file `memory\notes.md`
starts empty for the headline run and grows during it.

## 4. Confirm the final policy on the arm

```text
caap real run runs\<time>-pick_place_bowl\policy_final.py --trials 10 --speed-scale 0.5
```

Same cube spot every time. No model is called at all here (add `--judge` only if you want an advisory
vision verdict per trial; leave it off for the confirmation runs, so "zero LLM calls" is exact).

Run `caap run` and `caap real run` in **PowerShell or Windows Terminal**, not Git Bash: they refuse to
drive the arm without a real terminal (exit 3). Press `r` only after the prompt is on the screen;
keys typed ahead are dropped. Hold Esc or Space until the arm stops (both are ignored at prompts).

## 5. The previous approach, for the comparison (same model, same skills, same safety layer)

```text
caap baseline agent --episodes 10 --backend sim --model nemotron_super_vl_nebius:none --speed-scale 0.5
caap baseline agent --episodes 5 --backend real --model nemotron_super_vl_nebius:none --speed-scale 0.5   # you at the arm
```

## 6. The numbers and the page

```text
caap report runs\<time>-pick_place_bowl --compare --md --json-report
```

`REPORT.md` and `report.json` are written next to the run. Every number on the site, the slides, the
README and the form comes from them. The Lovable pack is in [lovable/](lovable/README.md).

## 7. Capture while it runs

Screen-record the terminal during sections 3 and 4 (Windows: Win+Alt+R), and film the arm with a
phone during section 4 and, if you have time, the agent on the arm. `scripts\make_media.ps1` turns
clips into the MP4 and poster the site wants.

## Freeze checklist (14:00)

- [ ] `python -m pytest -q` is green; `git status` is clean; `git push`.
- [ ] `runs\...\policy_final.py` copied to `policies\final.py` and committed.
- [ ] `REPORT.md` and `report.json` written from the final run; README results section filled from them.
- [ ] Fresh clone check: `git clone`, `uv pip install -e .`, `caap sim run policies\final.py`.
