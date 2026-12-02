# CaaP: all page, slide and form copy

This is every sentence the hosted site, the pitch deck and the submission form use, in reading order. No result number is typed by hand: every figure from the run is a **binding** such as `{policy.median_time_s}`, read from `report.json` (schema: `caap/report_schema.py`). The three external facts come from the table in section 0, and the one planning estimate (RoboLab GPU-hours, in the Q&A) is flagged where it appears. Sections 1 to 4 are generated from the same two files that Lovable receives in [PROMPT.md](PROMPT.md) (`src/content/site.ts` and `src/content/slides.ts`), so they match them word for word. Sections 5 and 6 (Q&A and form answers) are for the human and are not in the app.

## 0. How to read this file

**Bindings**

- `{a.b[0].c}` is a path into `report.json`. `{a[-1]}` is the last element of an array. `{models[key=nemotron_super_vl_nebius].price_in}` picks the array element whose `key` equals that value (the keys must match `models[].key` in the real report; if the coder was swapped, edit the key).
- Filters: `|usd` gives dollars ($0.30, $0.018), `|k` gives 41.2k, `|int` gives 41,200, `|x` gives 12.1x, `|s` gives 7.9 s, `|min` gives 11.7 min, `|refusals` turns `{"too_fast@3": 2}` into "too_fast at step 3 x2", and `|pos` means "treat as missing unless the number is above zero" (so "0/0 on the real arm" never appears).
- `{fact.ifr.value}` is an external fact from `src/content/facts.ts` (table below).
- `{manual.name}` is **not** in `report.json`: you fill it by hand (table in section 6).
- A sentence whose binding is missing is not shown. The site never prints a zero for "unknown".

**Voice.** Pages are neutral. Speaker notes and form answers are first person singular because this is a solo build (plan section 1). If you submit as a team, replace "I" with "we".

**Honesty rules (they apply to every sentence)**

1. The customer (automation integrators serving small and medium manufacturers) and any willingness to pay are labelled "hypothesis, not validated". No customer names, quotes or logos exist anywhere.
2. Closed models (Claude, GPT) are benchmark baselines only. Claude Code is disclosed as the developer tool that wrote the repository, and Lovable as the tool that generated the page and slides.
3. Apple's AMP1 and Poke & Wiggle are credited as inspiration. No Apple code is included.
4. RoboLab-120 appears only as a roadmap line (its public leaderboard currently pauses submissions).
5. If a baseline beats the policy on a row, the table shows it. Projections are labelled "PROJECTION, NOT MEASURED".
6. While `"illustrative": true`, every route shows "ILLUSTRATIVE DATA: layout preview, not results".

Some sentences are true only if the day went to plan (which model ran, which safety features were active). Section 7 lists them; check them at 14:25.

**External facts** (`src/content/facts.ts`; checked on 2 Dec 2026 as noted)

| id | value | what it says | source | check |
|---|---|---|---|---|
| `ifr` | 603,307 | industrial robots installed worldwide in 2025 | IFR, World Robotics 2026, [executive summary](https://ifr.org/img/worldrobotics/Executive_Summary_WR_2026_-_Industrial_Robots.pdf) | A web search of IFR's report page and press coverage returned "603,307 units (+11%)" for 2025, published 24 Sep 2026. The PDF itself could not be text-extracted in this session: **open it and find the figure before the pitch** (plan section 5 says the same). |
| `shah` | four to five times | what integration generally costs compared with the robot itself | Julie Shah in [MIT Sloan, 24 Aug 2021](https://mitsloan.mit.edu/ideas-made-to-matter/how-smaller-firms-can-harness-potential-collaborative-robots) | The page was fetched: "integration generally costs four to five times the cost of the actual robot." No study is named, so it is second-hand. The same article says it can be very difficult for small and medium firms to take this work in-house (used on the page). |
| `amp1` | 211 of 280 s | spent reasoning per successful real-world episode | Apple AMP1, [arXiv 2611.09892](https://arxiv.org/abs/2611.09892), Table 1 | Found in the HTML version: Total row, AMP1 execution 69 s, reasoning 211 s, total 280 s; the caption says the times are the mean over successful trials only, in real-world trials. The abstract page does not contain these numbers. The Apple affiliation is as stated in the repository README; it is not visible in the fetched text. |

Credit link (no number): [Poke & Wiggle, agentic robotics](https://pokeandwiggle.com/blog/agentic-robotics).

## 1. Product page `/`

### 1.1 Page frame (every route)

- Browser title: CaaP: Code as a Policy
- Meta description: An LLM writes, tests and revises one Python policy for a robot arm. The final policy runs with no LLM at all.
- Navigation: Product (/), Replay (/run), Results (/results), Slides (/slides); plus a GitHub link to https://github.com/rokbenko/caap.
- Banner, shown on every route when `illustrative` is true (not dismissible): **ILLUSTRATIVE DATA: layout preview, not results**
- Footer line: Data generated {generated_at}, schema {schema}.
  Binds to: `{generated_at}`, `{schema}`
- Footer notes: every line of `{notes[n]}` from report.json, in muted text.

### 1.2 Hero (`SITE.hero`)

- Eyebrow: Code as a Policy
- Headline (h1): **The robot is the cheap part.**
- Lead lines (each is shown only if its numbers exist):
  1. Integration generally costs {fact.shah.value} the robot itself (MIT's Julie Shah, 2021; a second-hand figure, no study named).
  2. CaaP lets an open LLM write the robot's program once, test it in simulation and on the real arm, and hand you plain Python.
  3. The final policy runs with {policy.llm_calls} LLM calls.
- Buttons: "Replay the run" (to /run), "See the numbers" (to /results), and "Try the sim playground" (only if `LINKS.playground` in src/content/facts.ts is set; opens in a new tab).
- Small line: Powered by NVIDIA Nemotron on Nebius Token Factory.
  Binds to: `{fact.shah.value}`, `{policy.llm_calls}`

### 1.3 Proof strip (`SITE.proof`)

- Label: Measured, not claimed
- Source line: Read from report.json, generated {generated_at}.
  Binds to: `{generated_at}`
- Tile 1: big number `{compare.speedup|x}`, label "faster per successful episode than the live LLM agent", label if the value is below 1: "the live LLM agent is faster per successful episode"
  - detail: {agent.median_wall_s|s} for the agent, {policy.median_time_s|s} for the frozen policy.
  Binds to: `{compare.speedup}`, `{agent.median_wall_s}`, `{policy.median_time_s}`
- Tile 2: big number `{policy.median_time_s|s}`, label "per successful episode, frozen policy, motion only"
  - detail: First correct version: {policy.first_time_s|s}.
  - detail: Physical floor at maximum speed: {policy.floor_s|s}.
  Binds to: `{policy.median_time_s}`, `{policy.first_time_s}`, `{policy.floor_s}`
- Tile 3: big number `{policy.llm_calls}`, label "LLM calls at run time"
  - detail: {synthesis.llm_calls|pos} LLM calls once, to write the policy.
  Binds to: `{policy.llm_calls}`, `{synthesis.llm_calls}`
- Tile 4: big number `{policy.sim_success}/{policy.sim_total|pos}`, label "simulated rollouts passed"
  - detail: {policy.real_success}/{policy.real_total|pos} on the real arm.
  Binds to: `{policy.sim_success}`, `{policy.sim_total}`, `{policy.real_success}`, `{policy.real_total}`

### 1.4 Problem (`SITE.problem`)

- Label: The problem
- Heading: **Every robot cell needs a program, and someone has to write it.**
- **Who [chip: Hypothesis, not validated]:** An automation integrator that builds robot cells for small and medium manufacturers.
- **How often [chip: Hypothesis, not validated]:** Every new part, variant or layout needs its own program, so the work repeats for every cell. This is a framing, not survey data.
- **What they do today:** They hand-program the cell, with teach pendants or scripts. MIT Sloan notes it can be very difficult for small and medium firms to take this work in-house.
- **The new workaround:** An LLM agent that steers the arm live. It makes the arm wait: Apple's AMP1 spent {fact.amp1.reasoning} of its {fact.amp1.total} s per successful real-world episode reasoning.
- **Would they pay? [chip: Hypothesis, not validated]:** Unknown. Willingness to pay is a hypothesis that has not been tested.
- Binds to: `{fact.amp1.reasoning}`, `{fact.amp1.total}`
- Three fact tiles (value, label, linked source), from src/content/facts.ts. See the facts table in section 0.

### 1.5 How it works (`SITE.how`)

- Label: How it works
- Heading: **One sentence in. One reviewable policy out.**
- Task line: Task: {task.text}
- Step 1, **Write**:
  - An open LLM writes one Python policy over a small, safe skill API for an SO-101 arm.
- Step 2, **Check**:
  - A static allow-list check, then simulated rollouts in MuJoCo.
  - Final policy: {policy.sim_success}/{policy.sim_total|pos} passed.
- Step 3, **Test for real**:
  - A trial on the arm with camera feedback; the LLM revises the code.
  - {synthesis.real_trials|pos} real trials in this run.
- Step 4, **Speed up**:
  - Shorter durations and merged waypoints, each candidate re-validated in simulation.
  - {policy.first_time_s|s} for the first correct version, {policy.median_time_s|s} for the final policy.
- Step 5, **Run forever**:
  - The final policy runs with no LLM in the loop.
  - {policy.llm_calls} LLM calls per episode.
- Binds to: `{task.text}`, `{policy.sim_success}`, `{policy.sim_total}`, `{synthesis.real_trials}`, `{policy.first_time_s}`, `{policy.median_time_s}`, `{policy.llm_calls}`

### 1.6 Watch it run (`SITE.watch`)

- Label: Watch it run
- Left video (`/media/agent_clip.mp4`, optional): **Live LLM agent (same model)**
  - caption: The same model steering the arm turn by turn.
  - caption: {agent.median_wall_s|s} per successful episode (median), {agent.median_llm_s|s} of it waiting for the LLM.
- Right video (`/media/policy_run.mp4`): **Frozen CaaP policy**
  - caption: The final policy on the SO-101.
  - caption: {policy.llm_calls} LLM calls at run time.
  - caption: {policy.median_time_s|s} per successful episode (median).
- Placeholder when a file is missing: "Recorded clip not available yet."
- Binds to: `{agent.median_wall_s}`, `{agent.median_llm_s}`, `{policy.llm_calls}`, `{policy.median_time_s}`

### 1.7 Models (`SITE.models`)

- Label: Models
- Heading: **Open weights on Nebius Token Factory**
- Intro 1: Nemotron 3.5 Super VL reads images and writes code, so one open model is the coder, the vision judge and the controller of the live-agent baseline. Nemotron 3.5 Lightning is the fast, text-only role.
- Intro 2: Closed models appear only as benchmark baselines in the results, marked as such. They are never part of the product path.
- Intro 3: Disclosure: Claude Code was the developer tool that wrote the repository. This page and the slides were generated with Lovable, an AI app builder.
- One card per entry of `{models[n]}`: id, provider, badge ("Open weights" or "Closed: benchmark baseline only"), each role word explained, and the price line "`{models[n].price_in|usd}` in, `{models[n].price_out|usd}` out per 1M tokens" (hidden if a price is null).
- Role glossary: **coder**: writes and revises the policy code; **judge**: reads before and after camera images and returns a verdict; **agent**: steers the arm live in the baseline; **fast**: fast, low-cost, text-only role; **bench baseline**: closed baseline in the open-vs-closed benchmark only.
- Usage line: Token Factory use for the whole synthesis: {synthesis.llm_calls|pos} calls, {synthesis.tokens_in|k} tokens in, {synthesis.tokens_out|k} out, {synthesis.usd|usd}.
  Binds to: `{synthesis.llm_calls}`, `{synthesis.tokens_in}`, `{synthesis.tokens_out}`, `{synthesis.usd}`

### 1.8 Responsible design (`SITE.responsible`)

- Label: Responsible design
- Heading: **Guardrails at every step**
- 1. **Sandboxed code.** Generated code runs only inside an AST allow-list sandbox, in a separate process with a timeout.
- 2. **Refusals before motion.** Every motion is validated and refused with a reason before it reaches the arm.
- 3. **Simulation gate.** A policy must clear the simulation gate before it may touch the robot.
- 4. **Humans in the loop.** A keyboard e-stop, a tracking-error watchdog and a human reset key on every real trial.
- 5. **No LLM at run time.** The final policy is fixed code that makes {policy.llm_calls} LLM calls, so it is easy to audit.
- 6. **Honest baselines.** Baselines use the same model, API and safety layer. Failures are reported and closed-model use is disclosed.
- Binds to: `{policy.llm_calls}`

### 1.9 Company and roadmap (`SITE.company`)

- Label: Who it is for
- Heading: **Why this could be a company**
- [chip: Hypothesis, not validated] Customer: automation integrators serving small and medium manufacturers.
- [chip: Hypothesis, not validated] Pricing idea: a per-cell licence or usage-based synthesis. Willingness to pay has not been tested.
- Why it could be a company: every cell an integrator ships is a program someone must write and maintain. CaaP makes the first working version fast and leaves auditable code.
- In this run, the whole synthesis from first draft to final policy took {synthesis.minutes|pos|min} and {synthesis.usd|usd} of LLM spend.
- Next:
  - Evaluate on RoboLab-120 with a held-out-seed protocol. The public leaderboard currently pauses submissions.
  - More tasks (a new task is a new YAML file) and more LeRobot arms.
- Binds to: `{synthesis.minutes}`, `{synthesis.usd}`

### 1.10 Credits and footer (`SITE.credits`, `SITE.footer`)

- Heading: **Credits and provenance**
- Design ideas from Apple's AMP1 (On Agentic Manipulation Policies, arXiv 2611.09892): timed min-jerk waypoints with refusals, images to the coder, a recovery skill, a notes file, reasoning effort as a dial. No Apple code is included.
- Poke & Wiggle's agentic robotics skills harness, Code as Policies and CaP-X for the code-as-policy framing.
- LeRobot (Apache-2.0) drives the SO-101. MuJoCo Menagerie robotstudio_so101 (Apache-2.0) is the simulated arm.
- Built with Claude Code as the developer tool. This page and the slides were generated with Lovable.
- Source code: github.com/rokbenko/caap (Apache-2.0).
- Built live at Accel AI Innovate Berlin, 2 Dec 2026.

## 2. Replay page `/run` (`SITE.run`)

- Heading: **Replay: how the policy was written**
- Intro 1: Each card is one version the model wrote.
- Intro 2: The bar shows how many simulated rollouts it passed. A refusal is a motion the safety layer rejected before it reached the arm. The list shows what the model changed.
- Chips (each shown only if its number exists): `{synthesis.iterations|pos} iterations`, `{synthesis.sim_runs|pos} simulation runs`, `{synthesis.real_trials|pos} real trials`, `{synthesis.llm_calls|pos} LLM calls`, `{synthesis.tokens_in|k} tokens in, {synthesis.tokens_out|k} out`, `{synthesis.minutes|pos|min}`, `{synthesis.usd|usd}`
- Phase glosses: **correctness**: Make it pass in simulation; **real**: Adapt it to the real arm with camera feedback; **speed**: Shorten the motion while it stays valid.
- Per version card, from `{synthesis.versions[n]}`: `version`, `phase`, `sim_success` of `sim_total` (the bar), `median_time_s`, `refusals` (shown as "too_fast at step 3 x2"), `changes`, `real_success` of `real_total` (only if not null), `usd`, `accepted`. Tag "Refusal repaired" when a refusal of the previous version is gone. Tag "Not accepted" when `accepted` is false.
- Buttons: "Play replay", "Pause", "Next version", "Show all"
- Speed ladder: First correct version: {policy.first_time_s|s}. Final policy: {policy.median_time_s|s}. Physical floor at maximum speed: {policy.floor_s|s}.
- Files: Policy file: {policy.path} | Run folder: {assets.run_dir}
  Binds to: `{synthesis.iterations}`, `{synthesis.sim_runs}`, `{synthesis.real_trials}`, `{synthesis.llm_calls}`, `{synthesis.tokens_in}`, `{synthesis.tokens_out}`, `{synthesis.minutes}`, `{synthesis.usd}`, `{policy.first_time_s}`, `{policy.median_time_s}`, `{policy.floor_s}`, `{policy.path}`, `{assets.run_dir}`

## 3. Results page `/results` (`SITE.results`)

- Heading: **Results**
- Intro 1: Every number on this page is read from report.json.
- Intro 2: If a baseline beats the policy on a row, the table shows it.

### 3.1 A. Live LLM agent vs frozen policy

Same model, same Skills API, same safety layer. The agent steers the arm turn by turn; the policy is fixed code.

Speed headline: "Speed multiple (agent time divided by policy time)": `{compare.speedup|x}`.

| Row | Live LLM agent | Frozen CaaP policy | Better is |
|---|---|---|---|
| Successes | `{agent.successes}/{agent.episodes\|pos} on {agent.backend}` | `sim {policy.sim_success}/{policy.sim_total\|pos}`<br>`real {policy.real_success}/{policy.real_total\|pos}` | n/a |
| Seconds per successful episode (median) | `{agent.median_wall_s\|s}` | `{policy.median_time_s\|s}, motion only` | lower |
| Where the time goes | `{agent.median_llm_s\|s} waiting for the LLM`<br>`{agent.median_motion_s\|s} moving` | `{policy.llm_calls} LLM calls`<br>`{policy.median_time_s\|s} moving` | n/a |
| LLM calls per episode | `{agent.calls_per_episode}` | `{policy.llm_calls}` | lower |
| Tokens per episode (in / out) | `{agent.tokens_in_per_episode\|k} / {agent.tokens_out_per_episode\|k}` | `none ({policy.llm_calls} LLM calls)` | n/a |
| USD per episode | `{agent.usd_per_episode\|usd}` | `{policy.usd_per_episode\|usd}` | lower |
| One-time synthesis | `not applicable` | `{synthesis.minutes\|pos\|min}`<br>`{synthesis.iterations\|pos} iterations`<br>`{synthesis.usd\|usd}` | n/a |
| Break-even | `not applicable` | `{compare.breakeven_episodes_time\|pos} episodes on time`<br>`{compare.breakeven_episodes_usd\|pos} episodes on cost` | n/a |
| Cost per 1,000 episodes | `{compare.cost_per_1000_agent\|usd}` | `{compare.cost_per_1000_caap\|usd}, synthesis only` | lower |

- Projection rows: chip "PROJECTION, NOT MEASURED", then `{compare.projection[n].label}` and `{compare.projection[n].usd_per_episode|usd}` per episode.
- Collapsed "Raw agent episodes": `{agent.rows[n]}` as a table with the columns `success`, `wall_s`, `llm_s`, `motion_s`, `llm_calls`, `usd`, `placement`, `error` (those that exist).

### 3.2 B. Open vs closed coder, simulation only

Same seed policy, same seeds, same frozen prompt. Closed models are baselines only.

- One row per `{bench.rows[n]}`. Columns (field: header): `model_key`: Model; `open_weights`: Weights; `passed`: Passed; `median_iters`: Median iterations; `median_minutes`: Median minutes; `usd_per_policy`: USD per working policy; `median_latency_s`: Median latency per call (s); `final_sim_success_median`: Final sim success (median); `final_cycle_s_median`: Final cycle time (median, s); `reasoning`: Reasoning; `notes`: Notes. Passed is shown as `passed`/`runs`; Weights is an Open or Closed badge from `open_weights`.
- No-model row "No model: scripted seed policy": `{bench.seed_policy.success}`/`{bench.seed_policy.total}` at `{bench.seed_policy.cycle_s|s}`.
- Protocol: every key and value of `{bench.protocol}` as small chips.

## 4. Slides: 7 slides, 5:00 including the demo

Time windows come from plan section 9 and add up to 5:00. The demo slide gets 90 s because the clips play while you speak; every other slide is spoken at about 140 words per minute. `[Brackets]` in the notes are stage directions, not words to say. The keys: right arrow next, left arrow back, F fullscreen, N notes, T timer, R reset timer, V play the videos, P play the replay, ? help.

### Slide 1: Problem

- Time window: 0:00-0:40 (40 s budget)
- Criterion chip: **Problem and company potential**
- Title: **The robot is the cheap part.**
- Three fact tiles (value, label, source):
  - `ifr`: **603,307** industrial robots installed worldwide in 2025. Source: IFR, World Robotics 2026
  - `shah`: **four to five times** what integration generally costs compared with the robot itself. Source: Julie Shah, MIT Sloan, 2021 (second-hand figure, no study named)
  - `amp1`: **211 of 280 s** spent reasoning per successful real-world episode (mean over successful trials). Source: Apple AMP1, arXiv 2611.09892, Table 1
- Statement (48 px): An LLM in the loop makes the arm wait.
- Measured line: Measured here: {agent.median_wall_s|s} per successful agent episode, {agent.median_llm_s|s} of it waiting for the LLM ({agent.backend}).
- Speaker notes (89 spoken words at the fixture's values, about 38 s at 140 words per minute):

  > The robot arm is the cheap part. Integration generally costs {fact.shah.value} the robot, says MIT's Julie Shah; a second-hand figure, no study named. {fact.ifr.value} industrial robots were installed in 2025, so this work repeats at scale. The obvious fix is an LLM that steers the arm live, but then the arm waits: Apple's AMP1 spent {fact.amp1.reasoning} of its {fact.amp1.total} seconds per successful real-world episode reasoning. I measured the same loop with Nemotron, {agent.backend} backend: {agent.median_wall_s} seconds per successful episode, {agent.median_llm_s} of them waiting for the model.

  Binds to: `{fact.shah.value}`, `{fact.ifr.value}`, `{fact.amp1.reasoning}`, `{fact.amp1.total}`, `{agent.backend}`, `{agent.median_wall_s}`, `{agent.median_llm_s}`

### Slide 2: Solution

- Time window: 0:40-1:10 (30 s budget)
- Criterion chip: **Product and user value**
- Title: **A sentence in. Reviewable code out.**
- Prompt box: **Task** `{task.text}`
- Flow (numbered): Write > Check > Test for real > Speed up > Run forever
- Result: The result is a file an integrator can read, diff and approve.  File chip: `{policy.path}`  Runtime: {policy.llm_calls} LLM calls at run time.
- Persona: For automation integrators serving small manufacturers. [chip: Hypothesis, not validated]
- Speaker notes (68 spoken words at the fixture's values, about 29 s at 140 words per minute):

  > CaaP uses the LLM once, at build time. One sentence in: {task.text} An open model on Nebius Token Factory writes a Python policy, tested in simulation and on the arm. What comes out is a file an integrator can read and approve, and it runs with {policy.llm_calls} LLM calls. The customer, an automation integrator, is a hypothesis, not validated.

  Binds to: `{task.text}`, `{policy.llm_calls}`, `{policy.path}`

### Slide 3: Demo

- Time window: 1:10-2:40 (90 s budget)
- Criterion chip: **Demo clarity**
- Title: **Replay, arm, numbers**
- Left video: **Live LLM agent (same model)** (`/media/agent_clip.mp4`, optional). Right video: **Frozen CaaP policy** (`/media/policy_run.mp4`).
- Below them: the compact iteration strip (key P replays it), then: First correct version: {policy.first_time_s|s}. Final policy: {policy.median_time_s|s}. Physical floor: {policy.floor_s|s}.
- Button: "Open the full replay" (opens /run in a new tab).
- Speaker notes (109 spoken words at the fixture's values, about 47 s at 140 words per minute):

  > Three beats. First, the replay. [Press P.] Each card is a version the model wrote. Version 1 passed {synthesis.versions[0].sim_success} of {synthesis.versions[0].sim_total} simulated rollouts. [If a refusal chip is visible, point at it.] The safety layer rejected that motion before the arm moved, and a later version repaired it. The final policy passes {policy.sim_success} of {policy.sim_total}. Second, the arm. [Press V. If the agent clip is missing, skip it and say the agent baseline is on the results slide.] On the left, the live agent: the arm waits while the model thinks. On the right, the frozen policy: {policy.median_time_s} seconds per episode, no model in the loop. Third, the numbers. The first correct version took {policy.first_time_s} seconds. The final policy takes {policy.median_time_s}. The physical floor at maximum speed is {policy.floor_s}. On the real arm it succeeded {policy.real_success} times out of {policy.real_total|pos}.

  Binds to: `{synthesis.versions[0].sim_success}`, `{synthesis.versions[0].sim_total}`, `{policy.sim_success}`, `{policy.sim_total}`, `{policy.median_time_s}`, `{policy.first_time_s}`, `{policy.floor_s}`, `{policy.real_success}`, `{policy.real_total}`

### Slide 4: Models

- Time window: 2:40-3:20 (40 s budget)
- Criterion chip: **Technical execution and Token Factory use**
- Title: **Open models on Nebius Token Factory**
- Left: compact model cards from `{models[n]}`.
- Right, vertical chain: Task sentence > LLM on Token Factory > Allow-list sandbox > Simulation gate > Safety layer > Arm
- Usage line: {synthesis.llm_calls|pos} LLM calls, {synthesis.tokens_in|k} tokens in, {synthesis.tokens_out|k} out, {synthesis.usd|usd} for the whole synthesis.
- Disclosure line: Closed models: benchmark baselines only. Claude Code wrote the repository.
- Speaker notes (86 spoken words at the fixture's values, about 37 s at 140 words per minute):

  > Everything in the product path runs on open weights on Nebius Token Factory. Nemotron 3.5 Super VL does the heavy work: it writes and revises the code, judges camera images, and steers the live agent, at {models[key=nemotron_super_vl_nebius].price_in|usd} in and {models[key=nemotron_super_vl_nebius].price_out|usd} out per million tokens. Nemotron 3.5 Lightning is the fast, text-only role. Why more than one? Different jobs, different price and speed. Closed models are benchmark baselines only, and Claude Code wrote the repository. The whole synthesis used {synthesis.llm_calls} calls, {synthesis.tokens_in|k} tokens in, {synthesis.tokens_out|k} out, {synthesis.usd|usd}.

  Binds to: `{models[key=nemotron_super_vl_nebius].price_in}`, `{models[key=nemotron_super_vl_nebius].price_out}`, `{synthesis.llm_calls}`, `{synthesis.tokens_in}`, `{synthesis.tokens_out}`, `{synthesis.usd}`

### Slide 5: Advantage

- Time window: 3:20-4:10 (50 s budget)
- Criterion chip: **Measurable model advantage**
- Title: **Measured, not claimed**
- Left, **A. Live agent against frozen policy**: big `{compare.speedup|x}`, the speed bars, then:
  - {agent.median_wall_s|s} against {policy.median_time_s|s} per successful episode.
  - Speed multiple: {compare.speedup|x}.
  - LLM calls per episode: {agent.calls_per_episode} against {policy.llm_calls}.
  - Break-even after {compare.breakeven_episodes_time|pos} episodes on time.
- Right, **B. Open against closed coders, simulation only**: the compact bench table, then: No-model row: scripted seed policy {bench.seed_policy.success}/{bench.seed_policy.total|pos} at {bench.seed_policy.cycle_s|s}.
- Bottom: If a baseline wins a row, the table shows it.
- Speaker notes (104 spoken words at the fixture's values, about 45 s at 140 words per minute):

  > Two comparisons, both measured. A: the same model steering the arm live, against its own frozen code. {agent.median_wall_s} seconds per successful episode against {policy.median_time_s}, a multiple of {compare.speedup|x}. {agent.calls_per_episode} model calls per episode against {policy.llm_calls}. Per thousand episodes that is {compare.cost_per_1000_agent|usd} for the agent against {compare.cost_per_1000_caap|usd} for the policy, synthesis only. The synthesis cost {synthesis.usd|usd} and {synthesis.minutes|min} once, and it breaks even after {compare.breakeven_episodes_time|pos} episodes on time. B: open against closed coders on the same loop, in simulation. [Point at the table and read the row that matters: iterations, minutes, dollars per working policy.] And the no-model row: the scripted seed policy scores {bench.seed_policy.success} of {bench.seed_policy.total} at {bench.seed_policy.cycle_s} seconds. If a baseline wins a row, the table shows it.

  Binds to: `{agent.median_wall_s}`, `{policy.median_time_s}`, `{compare.speedup}`, `{agent.calls_per_episode}`, `{policy.llm_calls}`, `{compare.cost_per_1000_agent}`, `{compare.cost_per_1000_caap}`, `{synthesis.usd}`, `{synthesis.minutes}`, `{compare.breakeven_episodes_time}`, `{bench.seed_policy.success}`, `{bench.seed_policy.total}`, `{bench.seed_policy.cycle_s}`

### Slide 6: Responsible

- Time window: 4:10-4:35 (25 s budget)
- Criterion chip: **Responsible design**
- Title: **Guardrails at every step**
- Six cards (3 x 2), numbered 01 to 06, the same six items as section 1.8.
- Speaker notes (67 spoken words at the fixture's values, about 29 s at 140 words per minute):

  > Guardrails at every step. Generated code runs only in an allow-list sandbox, every motion is validated and can be refused before it reaches the arm, and a policy must clear the simulation gate before it touches the robot. There is a keyboard e-stop and a human reset key. The final policy makes {policy.llm_calls} LLM calls, so it is fixed code you can audit. Closed-model use is disclosed.

  Binds to: `{policy.llm_calls}`

### Slide 7: Company

- Time window: 4:35-5:00 (25 s budget)
- Criterion chip: **Problem and company potential**
- Title: **Why this could be a company**
- Column **Hypothesis** [chip: Hypothesis, not validated]:
  - Customer: automation integrators serving small manufacturers.
  - Pricing idea: a per-cell licence or usage-based synthesis.
- Column **Why a company**:
  - Every cell an integrator ships is a program someone must write and maintain.
  - Here: {synthesis.minutes|pos|min} and {synthesis.usd|usd} from first draft to final policy.
- Column **Next**:
  - RoboLab-120 with a held-out-seed protocol. The public leaderboard currently pauses submissions.
  - More arms, and new tasks as new YAML files.
- Ask line (owner confirms or deletes): Ask: short conversations with automation integrators to test this hypothesis.
- Footer row: https://github.com/rokbenko/caap and the site's own address.
- Speaker notes (66 spoken words at the fixture's values, about 28 s at 140 words per minute):

  > Why a company: every cell an integrator ships is a program someone must write and maintain. CaaP makes the first working version fast, {synthesis.minutes|pos|min} and {synthesis.usd|usd} here, and leaves code you can audit. The customer, an automation integrator, and the pricing idea, a per-cell licence or usage-based synthesis, are hypotheses, not validated. Next: RoboLab-120, more arms, more tasks. Everything is open at github.com/rokbenko/caap. Thank you.

  Binds to: `{synthesis.minutes}`, `{synthesis.usd}`

Total: 589 spoken words, about 253 s at 140 words per minute, plus the clips playing on slide 3. That fits 5:00 with a few seconds to spare.


## 5. Q&A cheat sheet

Honest answers to the questions judges are likely to ask (plan sections 1, 7.2, 7.3 and 9). Numbers are bindings: read them off `/results` while you answer. Where an answer depends on how the numbers came out, it says "read the row" instead of assuming a winner.

**Will it overfit to one task?**
It is a compiler for cells, not a general policy. I measured one task, `{task.name}`, and claim nothing beyond it. A new task is a new YAML file and a new synthesis run. The roadmap is a held-out-seed evaluation.

**Why not a VLA (vision-language-action model)?**
VLAs typically need many teleoperated demonstrations to train and their behaviour is opaque. CaaP needs no demonstrations and produces code a person can read, diff and veto. I did not test a VLA, so I make no claim about generality against one.

**Is the agent baseline fair?**
Same model, same Skills API, same safety layer, same cube placements and speed scale; the environment ends the episode, not the model. The agent had {agent.successes} successes in {agent.episodes} episodes ({agent.backend}). The prompt and code are public in the repository and the raw rows are on `/results`. If the agent had won a row, the table would show it.

**Why is the dollar gap per episode small?**
With cheap open models the per-episode dollars are small on both sides ({agent.usd_per_episode|usd} against {policy.usd_per_episode|usd}), so I lead with seconds, no LLM at run time, cost per 1,000 episodes ({compare.cost_per_1000_agent|usd} against {compare.cost_per_1000_caap|usd}, synthesis only) and break-even after {compare.breakeven_episodes_time|pos} episodes on time. The projection at a frontier model's list price is labelled as a projection.

**Where is the advantage over closed models?**
Read the row in table B for `{bench.rows[model_key=nemotron_super_vl_nebius].model_key}` against `{bench.rows[model_key=claude_sonnet].model_key}`: dollars per working policy {bench.rows[model_key=nemotron_super_vl_nebius].usd_per_policy|usd} against {bench.rows[model_key=claude_sonnet].usd_per_policy|usd}, iterations {bench.rows[model_key=nemotron_super_vl_nebius].median_iters} against {bench.rows[model_key=claude_sonnet].median_iters}, latency per call {bench.rows[model_key=nemotron_super_vl_nebius].median_latency_s|s} against {bench.rows[model_key=claude_sonnet].median_latency_s|s}. Say plainly which side wins each column. The open-weights advantages that do not depend on a column are price per token ({models[key=nemotron_super_vl_nebius].price_in|usd} in, {models[key=nemotron_super_vl_nebius].price_out|usd} out per 1M tokens), the reasoning-effort dial and the freedom to swap the model with one flag.

**What did you build today?**
Everything except LeRobot, MuJoCo Menagerie and the models, written with Claude Code as the developer tool. The git log starts at 09:00 on 2 Dec 2026. This page and the slides were generated with Lovable from the prompts in `docs/lovable`.

**What is the business model?**
A hypothesis, not validated: a per-cell licence or usage-based synthesis, sold to automation integrators. I have not tested willingness to pay. The first step after today is conversations with integrators.

**Why not run RoboLab-120 today?**
It needs Linux and an RTX GPU; I have an Intel iGPU. The public leaderboard says submissions are temporarily paused. RoboLab-120 has no train and test split, so tuning a policy on its own tasks would not be zero-shot. It is a Franka in Isaac Lab, not an SO-101, and one full pass is roughly 24 to 36 GPU-hours before any revise loop (a planning estimate, not a measurement). It is on the roadmap with a held-out-seed protocol.

**What if the real arm fails?**
The pitch runs from recorded video; the live arm run is at my table. The fallback ladder is the hosted replay, then the recorded arm clip, then the PDF. The real-arm result in the report is {policy.real_success} of {policy.real_total|pos}, and failures are in the data.

**How do I know the numbers are real?**
Every number on the page, the slides and the form is read from one file, `report.json`, which the CLI writes from the run's own records. You can open it at `/data/report.json` on this site. The per-call records (`llm.jsonl`) and the episode records exist for the same run and I can show them. If the banner says ILLUSTRATIVE DATA, you are looking at a layout preview, not results.

**Is the final policy deterministic?**
The code path is: a frozen file with {policy.llm_calls} LLM calls, so the same inputs give the same commands. The physical world still varies: on the real arm it succeeded {policy.real_success} of {policy.real_total|pos}.

**What is the safety story if the LLM writes bad code?**
Generated code runs only inside an AST allow-list sandbox, in a separate process with a timeout (`tests/test_sandbox.py`). Every motion is validated and refused with a reason before it reaches the arm. A policy must clear the simulation gate before it may touch the robot. There is a keyboard e-stop, a tracking-error watchdog and a human reset key on every real trial.

**Why more than one model?**
Different jobs: a vision-capable coder and judge, a fast text-only role, and closed baselines for the comparison. Swapping any of them is one flag.

**Which closed models did you use, and for what?**
Closed models appear only as benchmark baselines in `caap bench` (simulation, never the arm), marked as such in the models table. Claude Code wrote the repository and Lovable generated this page and deck; neither is in the product path.

**What does it cost to run?**
At run time, {policy.usd_per_episode|usd} and {policy.llm_calls} LLM calls per episode. One-time synthesis: {synthesis.usd|usd}, {synthesis.minutes|min}, {synthesis.llm_calls} calls.

**What is next?**
Test the hypothesis with integrators, evaluate on RoboLab-120 with held-out seeds, add arms, and add tasks (a new task is a new YAML file).

## 6. Submission form answers

Adapted from plan Appendix D. They are written to be pasted into the form at 14:25 to 14:45, after the swap, once `report.json` has `"illustrative": false`. Replace every `{binding}` with the value shown on `/results` (or print them with the snippet in [CHECKLIST.md](CHECKLIST.md)); replace every `{manual.name}` as the table says. **Never paste a number from the illustrative fixture.**

| Placeholder | Where to read it |
|---|---|
| `{manual.site_url}` | the published address, for example `https://<name>.lovable.app` |
| `{manual.coder_alt_id}` | the models table: the open fallback or comparison coder, if one was used (delete its bullet if not) |
| `{manual.coder_alt_reason}` | one honest sentence on why it was used (only if it was) |
| `{manual.gpt_id}` | the models table: the GPT baseline, if it was run (delete if not) |
| `{manual.llm_calls}`, `{manual.llm_tokens}`, `{manual.llm_usd}` | `caap report --submission` or the totals of `llm.jsonl` for the whole day (synthesis, agent baseline and bench), cross-checked with the Token Factory console usage page |
| `{manual.reasoning_numbers}` | table B rows for Nemotron at reasoning low and at high: iterations, latency, dollars |

### D1. What did you build, and what problem does it solve?

> **Who has the problem, and how often.** Automation integrators who build robot cells for small and medium manufacturers (my target customer; a hypothesis, not validated). Every new part, variant or layout needs its own robot program, so they meet this problem on every cell they ship. Integration generally costs {fact.shah.value} the robot itself (MIT's Julie Shah, MIT Sloan, 2021; a second-hand figure, no study named), and MIT Sloan notes it can be very difficult for small and medium firms to take this work in-house.
>
> **What they do today.** They hand-program each cell with teach pendants or scripts. The newest alternative, an LLM agent that steers the arm live, is slow and pays per attempt: Apple's AMP1 spent {fact.amp1.reasoning} of its {fact.amp1.total} s per successful real-world episode reasoning.
>
> **Would they pay?** Unknown. I have not tested willingness to pay; my pricing idea, a per-cell licence or usage-based synthesis, is a hypothesis.
>
> **What I built.** CaaP turns a task sentence into one reviewable Python policy for an SO-101 robot arm. Nemotron 3.5 Super VL on Nebius Token Factory writes the code; {policy.sim_total} simulated rollouts and a real trial with camera feedback test and revise it; a speed phase tightens it. The final policy runs with {policy.llm_calls} LLM calls. Against the same model steering the arm live ({agent.backend}, {agent.successes} of {agent.episodes} successful), the frozen policy took {policy.median_time_s} s and {policy.usd_per_episode|usd} per episode against {agent.median_wall_s} s and {agent.usd_per_episode|usd}, and it repaid its {synthesis.minutes|min} and {synthesis.usd|usd} of synthesis after {compare.breakeven_episodes_time|pos} episodes on time and {compare.breakeven_episodes_usd|pos} on cost.
>
> **Why this could be a company.** Every cell an integrator ships is a program someone must write and maintain; CaaP makes the first working version fast and leaves auditable code. The next step is to test the willingness-to-pay hypothesis with integrators.

### D2. Models and Token Factory use

> - `{models[key=nemotron_super_vl_nebius].id}`: policy coder (writes and revises the code), vision judge (reads before and after camera images and returns a JSON verdict) and controller of the live-agent baseline. Chosen because it takes images and costs {models[key=nemotron_super_vl_nebius].price_in|usd} in and {models[key=nemotron_super_vl_nebius].price_out|usd} out per 1M tokens.
> - `{models[key=nemotron_lightning_nebius].id}`: the fast role, failure triage and lesson-note deduplication. **Verify against the `purpose` field of `llm.jsonl` before you submit; say only what the code actually did.**
> - `{manual.coder_alt_id}`: fallback coder and open-model comparison point, used because {manual.coder_alt_reason}. (Delete this bullet if it was not used.)
> - Closed models, benchmark baselines only: `{models[open_weights=false].id}` (and `{manual.gpt_id}` if it was run) in `caap bench`, which is simulation only. They are never in the default product path.
> - Developer tools: Claude Code wrote the repository; Lovable generated the hosted page and the slides from prompts kept in `docs/lovable`.
> - Why more than one model: different jobs (a vision-capable coder and judge, a fast text-only role) and an open-versus-closed comparison.
> - Evidence: Token Factory console usage screenshot; `llm.jsonl` totals for the day {manual.llm_calls} calls, {manual.llm_tokens} tokens, {manual.llm_usd}. The synthesis alone used {synthesis.llm_calls} calls, {synthesis.tokens_in|int} tokens in and {synthesis.tokens_out|int} out, {synthesis.usd|usd}.

### D3. Measurable model advantage

> Baselines: (A) the previous approach, the same model steering the arm live; (B) closed models as coders on the same synthesis loop; (C) no model, the scripted seed policy.
>
> (A) Per episode, live agent against CaaP policy: {agent.median_wall_s} s, {agent.calls_per_episode} LLM calls, {agent.usd_per_episode|usd}, {agent.successes} of {agent.episodes} successful ({agent.backend}) against {policy.median_time_s} s, {policy.llm_calls} calls, {policy.usd_per_episode|usd}, simulation {policy.sim_success} of {policy.sim_total} and real arm {policy.real_success} of {policy.real_total|pos}. That is a multiple of {compare.speedup|x} per successful episode. Break-even after {compare.breakeven_episodes_time|pos} episodes on time and {compare.breakeven_episodes_usd|pos} on cost. Per 1,000 episodes: {compare.cost_per_1000_agent|usd} against {compare.cost_per_1000_caap|usd} (synthesis only).
>
> (B) Per working policy, median of {bench.protocol.runs_per_model} runs in simulation: `{bench.rows[model_key=nemotron_super_vl_nebius].model_key}` {bench.rows[model_key=nemotron_super_vl_nebius].passed} of {bench.rows[model_key=nemotron_super_vl_nebius].runs} passed, {bench.rows[model_key=nemotron_super_vl_nebius].median_iters} iterations, {bench.rows[model_key=nemotron_super_vl_nebius].median_minutes|min}, {bench.rows[model_key=nemotron_super_vl_nebius].usd_per_policy|usd}, {bench.rows[model_key=nemotron_super_vl_nebius].median_latency_s|s} per call; `{bench.rows[model_key=claude_sonnet].model_key}` {bench.rows[model_key=claude_sonnet].passed} of {bench.rows[model_key=claude_sonnet].runs} passed, {bench.rows[model_key=claude_sonnet].median_iters} iterations, {bench.rows[model_key=claude_sonnet].median_minutes|min}, {bench.rows[model_key=claude_sonnet].usd_per_policy|usd}, {bench.rows[model_key=claude_sonnet].median_latency_s|s} per call. Add one line per further row of table B (the second open model, GPT). If a closed model wins a column, say so.
>
> (C) The scripted seed policy scores {bench.seed_policy.success} of {bench.seed_policy.total} at {bench.seed_policy.cycle_s|s}; the final policy scores {policy.sim_success} of {policy.sim_total} at {policy.median_time_s|s}.
>
> Control: reasoning effort low against high: {manual.reasoning_numbers}. Adaptation: swap the model with one flag; no fine-tuning.
>
> Proof: {manual.site_url}/results, {manual.site_url}/data/report.json, REPORT.md and bench.csv in the repository.

### D4. Responsible design (optional field; fill it)

> Generated code runs only inside an AST allow-list sandbox in a separate process with a timeout. Every motion is validated and refused with a reason before it reaches the arm. A policy must clear the simulation gate before it may touch the robot. There is a keyboard e-stop, a tracking-error watchdog and a human reset key on every real trial. The final policy makes {policy.llm_calls} LLM calls, so it is fixed code you can audit. Baselines use the same model, API and safety layer. Failures are reported and closed-model use is disclosed.

### D5. NVIDIA Nemotron bounty (read the field text first; no rules were found online)

> Nemotron 3.5 Super VL is coder, vision judge and agent controller on Token Factory; Nemotron 3.5 Lightning is the fast role. Measured effect of reasoning effort on iterations, latency and dollars: {manual.reasoning_numbers}. Full per-model usage is in `llm.jsonl`.

### Pitch Slides field

Paste `{manual.site_url}/slides`. If you applied fix-it F1 (HashRouter) paste `{manual.site_url}/#/slides` instead. Test it in an incognito window first. The deck must cover all six criteria; each slide carries a chip naming the one it covers (slides 1 and 7 cover problem and company potential, 2 product and user value, 3 demo clarity, 4 technical execution and Token Factory use, 5 measurable model advantage, 6 responsible design).

### Live product link field

Paste `{manual.site_url}/`.

## 7. Claims that depend on how the day went (verify at 14:25)

The copy was written from the plan and the repository as they stood at about 10:30 on 2 Dec 2026, before the build. These statements are true only if the final system matches; check each one against the code, the run folder and `report.json`, and edit `src/content/*.ts` or the form text where it does not.

1. **Models and host.** Nemotron 3.5 Super VL on Nebius Token Factory was the coder, vision judge and live-agent controller. Check `models[]` in `report.json` and the `model_key` and provider columns of `llm.jsonl`. `config/models.yaml` ends its fallback chain with an NVIDIA-hosted row; if any product-path call used it, change "on Nebius Token Factory" (hero line, models heading, slides 2 and 4, D1, D2).
2. **Coder swap.** If the coder was swapped after the 11:30 or 12:30 gate, every sentence that names Nemotron as the coder changes, and the keys inside `{models[key=...]}` must match the real `models[].key` values.
3. **Fair baseline.** The live agent used the same model, Skills API, safety layer, placements and speed scale as the policy runs (plan 7.2). Check that `agent.model_key` is the coder's key.
4. **The fast role.** "Failure triage and lesson-note deduplication" for Nemotron 3.5 Lightning is from the plan's draft. Check `llm.jsonl` for what that model was actually asked to do; if it was unused, say so or drop the sentence.
5. **Safety claims.** The AST allow-list sandbox (`tests/test_sandbox.py` passes), the simulation gate (exit code 3 for an unvalidated policy), the keyboard e-stop, the tracking-error watchdog and the human reset key all exist and were active during the real trials.
6. **No LLM at run time.** `policy.llm_calls` is 0, and `caap sim run` of the final policy works with the network off (the plan's fresh-clone check at 14:20).
7. **Closed models.** No closed model is in the default chain of `config/models.yaml`; Claude and GPT ran only in `caap bench`.
8. **The real arm.** Quote `policy.real_success` of `policy.real_total` as it is. Do not write "reliable" if it is low; the table shows failures on purpose.
9. **External facts.** Open the IFR PDF and find 603,307 (section 0). The Shah and AMP1 figures were read at their sources on 2 Dec 2026.
10. **Repository and credits.** `rokbenko/caap` is public and its README carries the credits that the page repeats (Apple's AMP1 ideas with no Apple code, Poke & Wiggle, Code as Policies, CaP-X, LeRobot, MuJoCo Menagerie).
