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
caap real run policies/seed_policy.py --trials 2 --speed-scale 0.5 --supervisor none
```

Per trial: reset the cube on the tape, press `r`, watch, then `y` / `n` (Enter accepts the automatic
check). Esc or Space is the e-stop; keep a hand on the power switch.

`--supervisor none` means no model can touch these first trials. Without it a failed trial asks for one
more key: `s` lets the supervisor (Nemotron 3.5 Super VL) finish it from where the arm is, `n` leaves it
failed, `q` ends the run. Use that once the arm has behaved for a while, and read "When a trial fails" in
[OPERATOR.md](OPERATOR.md) first.

If `caap robot status` says the control tick is slower than 30 ms (it prints the bus timing), every
motion takes longer than in the simulation: raise `watchdogs.episode_timeout_s` from 40 to 60 in
`config/so101.yaml` before you run, or an honest slow episode is cut off at 40 s.

## 3. The loop

The coder is `nemotron_super_vl_nebius:none`: Nemotron 3.5 Super VL with reasoning off. Measured on
Token Factory on 2 December: one call takes 3 to 5 seconds and a whole simulation loop under 2 minutes.
With its default reasoning one call took up to 85 seconds and the loop 10.7 minutes. Both reached 9 of 10
on the loop's placements. On 50 new ones the slow run's policy did somewhat better, 45 against 41, and was
slower per episode. One run each, so treat it as a hint. At the arm you wait for every revision, which is
why reasoning is off here. `--seeds 30` gives a stricter gate for about 20 seconds more per version.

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

Same cube spot every time. The policy calls no model. If a trial fails, the program offers the
supervisor. The trial stays a failure of the policy either way, and a rescue is listed next to it with
its diagnosis, its time and its price. For a run with exactly zero model calls add `--supervisor none`
and leave `--judge` (an advisory vision verdict per trial) off.

Run `caap run` and `caap real run` in **PowerShell or Windows Terminal**, not Git Bash: they refuse to
drive the arm without a real terminal (exit 3). Press `r` only after the prompt is on the screen;
keys typed ahead are dropped. Hold Esc or Space until the arm stops (both are ignored at prompts).

## 5. The previous approach, for the comparison (same model, same skills, same safety layer)

```text
caap baseline agent --episodes 10 --backend sim --model nemotron_super_vl_nebius --wall-cap 300 --speed-scale 0.5
caap baseline agent --episodes 5 --backend real --model nemotron_super_vl_nebius --wall-cap 300 --speed-scale 0.5   # you at the arm
```

Use the model's **default reasoning** here, without `:none`. The live agent needs it: in simulation it
succeeded in 6 of 10 episodes with reasoning and in 0 of 10 without. Comparing against the version with
reasoning off would make CaaP look better than it is. `caap report` compares with the newest agent run in
`runs/`, so start the agent you want in the table last.

## 6. The numbers and the page

```text
caap report runs\<time>-pick_place_bowl --compare --md --json-report
```

The report finds the trials of section 4 by itself: every `caap real run` of exactly this policy file
counts, the failed trials too, and takeovers get their own section. A changed file is another policy.

`REPORT.md` and `report.json` are written next to the run. Every number on the page, the slides, the
README and the form comes from them.

The page and the slides are plain HTML in `site/`. They read their numbers from `site/data.js`:

```text
python siteuild.py runs\<time>-pick_place_bowl     # with the trials on the arm, without the argument: simulation only
git add site && git commit -m "Site: results from the arm"
powershell -File scripts\publish_site.ps1             # https://rokbenko.github.io/caap/ and .../slides.html
```

## 7. Capture while it runs

Screen-record the terminal during sections 3 and 4 (Windows: Win+Alt+R), and film the arm with a
phone during section 4 and, if you have time, the agent on the arm. `scripts\make_media.ps1` turns
clips into the MP4 and poster the page and the slides look for (`site/media/policy_run.mp4` and
`site/media/agent_clip.mp4`). Without them the page hides the videos and the slides show the replay.

## Freeze checklist (14:00)

- [ ] `python -m pytest -q` is green; `git status` is clean; `git push`.
- [ ] `runs\...\policy_final.py` copied to `policies\final.py` and committed.
- [ ] `REPORT.md` and `report.json` written from the final run; README results section filled from them.
- [ ] Fresh clone check: `git clone`, `uv pip install -e .`, `caap sim run policies\final.py`.
