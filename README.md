<div align="center">

# CaaP: Code as a Policy

**3rd place among all submissions at the [Accel AI Innovate: Berlin](https://builderbase.com/event/accel-ai-innovate-berlin) hackathon, 2 December 2026**

### The model writes the policy. The robot runs the code.

**Written by a model you can own. Run with no model at all.**

One sentence in, one Python file out. An LLM writes the file, a simulator tests it, a person at the arm judges it, and the LLM fixes what failed. When the robot goes to work, the file runs alone, with no model, no network and no token bill. And if it ever gets stuck, a supervisor model takes over where the arm stopped, finds out why and finishes the job.

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-76B900)](LICENSE)
[![Python 3.12 or newer](https://img.shields.io/badge/python-3.12%2B-3776AB)](pyproject.toml)
[![Coder: Nemotron 3.5 Super VL](https://img.shields.io/badge/coder-Nemotron%203.5%20Super%20VL-76B900)](#models)
[![Served by Nebius Token Factory](https://img.shields.io/badge/served%20by-Nebius%20Token%20Factory-1F2937)](https://tokenfactory.nebius.com)
[![Simulator: MuJoCo](https://img.shields.io/badge/simulator-MuJoCo-0B7285)](https://mujoco.org)
[![Arm: SO-101 with LeRobot](https://img.shields.io/badge/arm-SO--101%20with%20LeRobot-E8590C)](https://github.com/huggingface/lerobot)
[![LLM calls by the policy: 0](https://img.shields.io/badge/LLM%20calls%20by%20the%20policy-0-111111)](#where-the-model-sits)
[![Supervisor: Nemotron 3.5 Super VL](https://img.shields.io/badge/supervisor-Nemotron%203.5%20Super%20VL-A21CAF)](#when-the-policy-gets-stuck)

**[Product page](https://rokbenko.github.io/caap/)** · **[Slides](https://rokbenko.github.io/caap/slides.html)** · **[The idea](#the-idea)** · **[Privacy](#what-leaves-the-building)** · **[How it works](#how-it-works)** · **[Supervisor](#when-the-policy-gets-stuck)** · **[Results](#results)** · **[Quickstart](#quickstart)** · **[On a real arm](#on-a-real-arm)** · **[Safety](#safety)** · **[Limits](#limits)** · **[Credits](#credits-and-prior-work)**

<img src="docs/assets/arm.gif" width="720" alt="A phone video of the physical SO-101 arm running the file Nemotron wrote, which picks up a paper ball and drops it into a cut-down coffee cup. Real time at 1x speed with a running clock, one take. The policy's recorded time was 15.1 seconds, and it called no model.">

### This video runs at 1x. Nothing is sped up.

The arm never waits for a model, because the file calls none. A video of an LLM steering the arm live would need speeding up: in our simulation, with a cube and a bowl, the same model took 75.4 s per success.

<sub>Nemotron's file on the physical arm, one take, no model call: a paper ball into a coffee cup, from a spot taught by hand. One of 3 successes in 6 runs.</sub>

<img src="docs/assets/report.svg" width="880" alt="Terminal output of caap report: the same model steering the arm live, compared with the policy it wrote. Speed, cost per episode and LLM calls at run time.">

<sub>Real output of caap report. Nemotron 3.5 Super VL with its default reasoning against the policy it wrote, ten simulated episodes each. Details under <a href="#results">Results</a>.</sub>

</div>

> [!IMPORTANT]
> **Status on 2 December 2026.** The file Nemotron wrote has worked on the physical arm, with no model call and with its text unchanged: [3 of 6 runs, and 3 of 4 after one adjustment in our arm code](#on-the-physical-arm). Every other number on this page is from simulation.

## The idea

### A policy you can read

In robotics, a **policy** is whatever turns what the robot sees into what it does next. Most of the time it is a neural network. Images go in, joint angles come out, and what happens in between is weights. Training one usually takes many demonstrations, and nobody can review it before it moves a motor.

A policy can also be a **program**. In 2022, [Code as Policies](https://arxiv.org/abs/2209.07753) showed that "code-writing LLMs can be re-purposed to write robot policy code, given natural language commands". A program is made of things engineers already know how to handle: steps, conditions, measurements, and calls to a small set of robot skills. You can read it, diff it, test it and keep it in git.

CaaP takes that idea and adds what makes code trustworthy everywhere else: **tests, feedback and a release gate**.

### Where the model sits

| | Neural policy | Live LLM agent | CaaP |
|---|---|---|---|
| **When the model works** | during training and at every control step | at every turn of every episode | while the policy is being written, and when it gets stuck |
| **What runs on the robot** | network weights | whatever the model writes next | one Python file |
| **Can you review it before it moves?** | no | no, the code does not exist yet | yes, line by line |
| **What a new situation costs** | new demonstrations | more thinking, on the spot | one rescue, then one more round of the loop |
| **What the thousandth episode costs** | inference | the same tokens as the first one | motion time only |

### What leaves the building

Does our data leave the company? [Two out of three German companies that use AI](https://www.bitkom.org/Presse/Presseinformation/Erstmals-nutzt-Mehrheit-Unternehmen-KI) name data protection as an obstacle, more than any other reason (Bitkom, September 2026). For a robot that a hosted model steers live the answer is uncomfortable: a fresh picture of the work cell, on every turn of every episode.

| | Live agent on a closed API | CaaP, Nemotron on Token Factory | CaaP, Nemotron on your own server |
|---|---|---|---|
| While the program is written | no program exists in advance | the task, test results and pictures | nothing |
| **While the robot works** | a camera picture on every turn | **nothing** | **nothing** |
| When it gets stuck | a camera picture on every turn | the file, the log and a picture | nothing |
| What we ran on 2 December 2026 | simulation | simulation | the whole loop with every outside connection blocked and a stand-in model |

The finished file calls no model and opens no connection. The model that writes it can be yours: Claude and the frontier GPT models cannot be downloaded, and Nemotron 3.5 Super VL can. [How to keep everything in the building](#keep-everything-in-the-building) takes one line in the settings.

### What Apple measured

In November 2026 Apple published [On Agentic Manipulation Policies](https://apple-aiml-research.github.io/ml-amp/) ([paper](https://arxiv.org/abs/2611.09892)). Their system, AMP1, is a policy "in which a generalist AI model commands the manipulator directly, adapting its actions as the task unfolds". The model writes a few lines of Python, a harness runs them, the model looks at the result and writes the next lines.

It works remarkably well: **104 of 108** real-world trials succeeded. It is also slow, and the authors say so: "AMPs are not yet practical, as the robot spends much of each episode waiting for the model to reason." An average successful trial took 280 seconds. The arm was moving for 69 of them.

```mermaid
%%{init: {"themeVariables": {"pie1": "#76B900", "pie2": "#FACC15", "pieSectionTextColor": "#111111", "pieOpacity": "1", "pieStrokeColor": "#3F6212", "pieOuterStrokeColor": "#3F6212"}}}%%
pie showData
    title One successful AMP1 trial on average, in seconds (Apple, Table 1)
    "Waiting for the model to reason" : 211
    "Robot moving" : 69
```

The paper also names a way out: "reusing generated code". CaaP is what you get when you follow that thought to its end. If tomorrow's job is the same as today's, **keep the code and skip the waiting**.

```mermaid
flowchart TB
    subgraph LIVE["A live agent thinks in every episode"]
        direction LR
        a1["Look"] --> a2["Model<br/>reasons"] --> a3["A few lines<br/>of code"] --> a4["Arm<br/>moves"]
        a4 -- "again, every turn" --> a1
    end
    subgraph CAAP["CaaP thinks once, then repeats"]
        direction LR
        b1["Model writes<br/>the policy"] --> b2["Simulator<br/>tests it"] --> b3["Person and<br/>arm test it"] --> b4[["policy_final.py"]] ==> b5["Episode 1, 2, 3 ...<br/>without a model"]
        b2 -. "what failed" .-> b1
        b3 -. "what failed" .-> b1
    end
    LIVE ~~~ CAAP
    CAAP ~~~ space["<br/><br/><br/>"]
    classDef model fill:#76B900,stroke:#3F6212,color:#111111
    classDef file fill:#FACC15,stroke:#A16207,color:#111111
    classDef empty fill:none,stroke:none,color:none
    class a2,b1 model
    class b4 file
    class space empty
```

### What you give up

Apple's paper is just as clear about the weakness of programs written before execution: "the generalist model is not in the loop and cannot reconsider the overall control strategy as the task unfolds". That is true of every frozen program, and it decides where CaaP belongs.

| A good fit | A poor fit |
|---|---|
| The same job, many times over | A different job every time |
| A known cell where a few things vary | An open and cluttered scene |
| Slow, deliberate motion | Contact-rich or dynamic motion |
| Someone has to approve what will run | Nobody will ever read the code |

It is also why CaaP does not leave the program alone with a problem. A policy that cannot finish does not improvise. It stops and returns `failed: <reason>`. While the policy is still being written, the loop hands that reason, the timings and the pictures to the model for the next version. Once the policy is at work, [a supervisor takes over](#when-the-policy-gets-stuck).

## How it works

```mermaid
flowchart TD
    task(["One sentence: pick up the cube and put it in the bowl"]) --> write
    know[/"18 skills, the rules, one example, lessons so far"/] --> write

    subgraph S1["1 · Write"]
        write["LLM writes policy_vN.py"] --> static{"Only allowed code?"}
        static -- "no, with line numbers" --> write
    end

    static -- "yes" --> roll

    subgraph S2["2 · Simulate"]
        roll["10 random cube placements in MuJoCo"] --> gate{"9 of 10 or better?"}
    end

    gate -- "no: refusals, failing placements, a picture" --> write
    gate -- "yes" --> trial

    subgraph S3["3 · Real arm"]
        trial["A person resets the cube and presses r"] --> verdict{"Did it work? y or n"}
    end

    verdict -- "n: timings, errors, photos before and after" --> write
    verdict -- "y, twice in a row" --> speed

    subgraph S4["4 · Speed"]
        speed["LLM shortens the motion"] --> faster{"As reliable and at least 2% faster?"}
        faster -- "no, with the reason" --> speed
    end

    faster -- "yes, and it survives the arm" --> final[["policy_final.py"]]

    classDef llm fill:#76B900,stroke:#3F6212,color:#111111
    classDef check fill:#E0F2FE,stroke:#0369A1,color:#111111
    classDef human fill:#FFEDD5,stroke:#C2410C,color:#111111
    classDef done fill:#FACC15,stroke:#A16207,color:#111111
    class write,speed llm
    class static,gate,faster,roll check
    class trial,verdict human
    class final done
```

Green is the model, blue is a machine check, orange is a person. A revision made after a failed trial goes back through the static check and the simulator **before** it may touch the arm again.

<details>
<summary><b>1 · Write.</b> What the model is given, and what it must answer</summary>

<br>

The prompt is built from the task sentence, measured facts about the scene, the docstrings of the 18 skills, the rules of the sandbox, one example policy that shows the file format, and the lessons learned so far. The model has to answer with three things: what it changed and which feedback made it change that, at most three general lessons, and exactly one Python file.

Lessons are kept in [`memory/notes.md`](memory/notes.md), deduplicated and capped at 40 lines, and go into the next prompt.

</details>

<details>
<summary><b>2 · Simulate.</b> A simulator that is wrong on purpose</summary>

<br>

Ten random cube placements run in MuJoCo with the SO-101 model from MuJoCo Menagerie. The servos lag, and the camera is imperfect by design: noisy pixels, a slightly wrong viewing pose and a constant error of 5 mm that changes from episode to episode. A policy that only works with perfect eyes fails here, where failing is free.

The gate is 9 of 10. Once a version passes, the loop spends up to two more tries on the placements that still fail. This is what Nemotron read after its first version failed, shortened by the details of each placement:

```text
[SIM FEEDBACK v1] success=0/10 median_time=n/a
refusals (reason@step): too_fast@0 x14, joint_limit@0 x9
failing seeds (4 shown of 4):
  ...
self-verdict agreement: 10/10
(attached: wrist-camera keyframe of a failing seed)
```

Its second version lowered the carry height, gave every move more time, and passed 9 of 10.

</details>

<details>
<summary><b>3 · Real arm.</b> A person resets, presses one key and judges</summary>

<br>

Simulation never tells the whole story, so the loop asks for a few real trials, five by default. For each one a person puts the cube back, presses `r`, watches, and answers `y` or `n`. The model receives the verdict, the time of every segment, the tracking error, the gripper opening at the grasp, and a photo from before and after. Two successes in a row end this phase.

</details>

<details>
<summary><b>4 · Speed.</b> Faster only counts if it is still reliable</summary>

<br>

The model is told the current time and the physical floor, the time the arm would need at its speed limit. A faster candidate replaces the current policy only if it passes at least as many simulated placements, is at least 2% faster, and then survives the real arm. Otherwise the loop says why and goes back to the last version that worked.

Below is a real excerpt. Nemotron merges waypoints to save time and breaks the policy, the loop rejects it, and the next version changes four numbers and is accepted.

<img src="docs/assets/loop.svg" width="880" alt="Terminal output of caap run during the speed phase: version 5 scores 0 of 10 and is rejected, version 6 scores 9 of 10 at 13.8 seconds and is accepted.">

</details>

### What a policy looks like

This is part of a policy Nemotron 3.5 Super VL wrote ([the whole file](results/simulation/nemotron-reasoning-off/20261202-120222-pick_place_bowl/policy_final.py)). Every tunable number lives in `PARAMS`, so a later revision can change a number without touching the logic.

```python
PARAMS = {
    "hover_z": 0.05,
    "grasp_z": 0.02,
    "lift_z": 0.10,
    "t_approach": 1.2,
    "t_descend": 0.8,
    "t_lift": 0.8,
    "t_transport": 1.2,
    "grip_force": 60.0,
    "x_off": 0.0,
    "y_off": 0.0,
}


def plan_and_execute(s, waypoints):
    for _ in range(3):
        plan = s.plan(waypoints)
        if plan.ok:
            return s.execute(plan)
        s.log(f"plan refused: {plan.reason} step {plan.step} joint {plan.joint}")
        if plan.reason == "too_fast":
            waypoints = [(w[0], w[1], w[2], w[3], w[4] * 1.4, w[5]) for w in waypoints]
        else:
            return False
    return False


def run(s):
    ...
    s.mark("grasp")
    if not plan_and_execute(s, [(x, y, PARAMS["grasp_z"], yaw, PARAMS["t_descend"], 0)]):
        return "failed: descent refused"
    s.close_gripper(PARAMS["grip_force"])
    if not s.is_holding():
        return "failed: the gripper closed on nothing"

    s.mark("lift")
    if not plan_and_execute(s, [(x, y, PARAMS["lift_z"], yaw, PARAMS["t_lift"], 1)]):
        return "failed: lift refused"
    ...
```

### Every motion is a question first

A policy never commands a motor. It asks `plan()` whether a list of timed waypoints is possible, and nothing moves until the answer is yes. A refusal says what is wrong and where, so the code can repair it.

```mermaid
sequenceDiagram
    participant P as Policy in the sandbox
    participant S as Skills
    participant A as Arm
    P->>S: plan: be 5 cm above the cube in 0.8 s
    S-->>P: refused: too_fast, step 0, shoulder_lift
    P->>S: plan: the same point in 1.2 s
    S-->>P: ok
    P->>S: execute(plan)
    loop every 20 ms
        S->>A: one checked joint command
        A-->>S: joint angles
    end
    S-->>P: finished
```

| Refusal | Meaning | Usual repair |
|---|---|---|
| `unreachable` | the best solution misses the point by more than 5 mm | move the target |
| `too_fast` | a joint would exceed its speed limit | give that step more time |
| `joint_limit` | a joint would leave its range | lower the height or change the yaw |
| `workspace` | the point is outside the allowed box | move the target |

Between two waypoints the hand follows the minimum-jerk curve $s(u) = 10u^3 - 15u^4 + 6u^5$, which starts and ends with zero speed and zero acceleration. Its top speed is 1.875 times its average speed. That is why a move that looks easy on paper can still be refused.

### When the policy gets stuck

Sooner or later a frozen policy meets something its author never saw. The gripper closes on nothing, the code crashes, the clock runs out, or the policy says `done` and the bowl is empty. That is when CaaP calls its **supervisor**. By default this is Nemotron 3.5 Super VL with its full reasoning.

```mermaid
flowchart TD
    run[["policy_final.py runs alone, without a model"]] --> check{"Is the task done?"}
    check -- "yes" --> done(["Done. No model was called"])
    check -- "no: it gave up, crashed, got stuck or was wrong" --> person["On the real arm, a person presses s first"]
    person --> read

    subgraph SUP["Supervisor: Nemotron 3.5 Super VL"]
        read["Reads the policy, the reason, the log<br/>and a fresh picture"] --> say["Says in one sentence what went wrong"]
        say --> act["Writes a few lines of code"]
        act --> look["They run, it sees the result"]
        look -- "not done yet" --> act
    end

    look -- "the environment says the task is done" --> rescued(["Rescued, with a diagnosis on file"])
    look -- "8 turns or 3 minutes are over" --> lost(["Not rescued. The arm holds, a person decides"])

    classDef llm fill:#76B900,stroke:#3F6212,color:#111111
    classDef check fill:#E0F2FE,stroke:#0369A1,color:#111111
    classDef human fill:#FFEDD5,stroke:#C2410C,color:#111111
    classDef done fill:#FACC15,stroke:#A16207,color:#111111
    class read,say,act llm
    class check,look check
    class person,lost human
    class run,done,rescued done
```

It starts where the arm stopped, not from the beginning. It works the way Apple's agent does, a few lines of code at a time, with a look at the result in between. So the slow and expensive way of working becomes the exception instead of the rule. This is one real rescue from the [results](#how-often-does-the-supervisor-save-the-day) below, as the terminal showed it:

<img src="docs/assets/rescue.svg" width="880" alt="Terminal output of a takeover in simulation. The policy says: failed, the gripper closed on nothing. Nemotron 3.5 Super VL takes over, works for four turns and finishes the task in 57 seconds for 1.5 cents. Its diagnosis: the policy missed the cube by a few millimetres and gave up instead of looking again.">

- **A rescue never improves the score of the policy.** Success counts what the file did alone. The rescue is reported next to it, with its diagnosis, its time and its price.
- **The supervisor does not grade itself.** The environment decides whether the task is done.
- **Nobody continues after an emergency stop.** Only a policy that failed, crashed, ran out of time or was wrong can be taken over.
- **It can be anything.** Pass another model with `--supervisor claude_sonnet`, or your own class with `--supervisor package.module:factory`. The class needs a name and a `take_over(case)` method, and it gets the arm through the same safety layer. That is the place for a vision-language-action model. We have not tried one yet.

## Results

**One task, in simulation:** pick up a 3 cm cube and put it in a 12 cm bowl, at the half speed the real arm starts with. Every number comes from `caap report` or `caap sim run`, and the reports, the policies and the model logs are in [`results/simulation`](results/simulation).

### The same model, used both ways

The live agent gets the same skills, the same motion checks and a fresh camera picture on every turn. CaaP uses the model once to write the policy, then runs the file.

| Model | Who decides at run time | Success | Time per successful episode | LLM calls | LLM cost | Cost of writing the policy |
|---|---|---|---|---|---|---|
| **Nemotron 3.5 Super VL**, default reasoning | live agent | 6 of 10 | 75.4 s | 6.9 | $0.033 | none |
| | **CaaP policy** | **9 of 10** | **17.6 s** | **0** | **$0** | 10.7 min and $0.10 |
| **Nemotron 3.5 Super VL**, reasoning off | live agent | 0 of 10 | no success | 10 | $0.008 | none |
| | **CaaP policy** | **9 of 10** | **13.2 s** | **0** | **$0** | 1.8 min and $0.02 |
| **Claude Sonnet 5.5**, closed, for comparison | live agent | 10 of 10 | 21.1 s | 3.7 | $0.033 | none |
| | **CaaP policy** | **10 of 10** | **12.3 s** | **0** | **$0** | 1.8 min and $0.16 |

### On the physical arm

The file Nemotron wrote in the simulator went onto a real SO-101 without changing a character. A paper ball and a cut-down coffee cup stood in for the cube and the bowl. The ball lay on one taught spot, so the camera did not have to find it.

| Policy | Written by | Success, every run counted | Time per successful run | Model calls |
|---|---|---|---|---|
| [`policy_final.py`](results/simulation/nemotron-reasoning-off/20261202-120222-pick_place_bowl/policy_final.py) | **Nemotron 3.5 Super VL**, reasoning off | **3 of 6** | **15.2 s** | **0** |
| the baseline | outside the loop | 1 of 6 | 25.3 s | 0 |

- **The first two runs of Nemotron's file failed, most likely because of our arm code.** It picked the ball up, then it was told that the jaws held nothing, because they squash a paper ball flatter than a cube. We lowered that limit, pressed the ball firmer and left the file alone. After that it was 3 of 4.
- **The baseline went first and paid for the setup.** Its runs include a dry run on an empty table and the runs in which a person set the height of the hand. It moved at 0.3 speed, Nemotron's file at 0.65.
- **Success is the verdict of the person at the arm.** The automatic check of the bowl had not been calibrated.
- **It is one object, one spot and a handful of runs.** No live agent has run on the arm, so every comparison with it is simulation. Every run with its record, and the calibration of that table, is in [`results/arm`](results/arm).

### Open against closed

As a pilot the open model loses. As an author it draws level.

| | Nemotron 3.5 Super VL, open weights | Claude Sonnet 5.5, closed |
|---|---|---|
| As the pilot, steering live | 6 of 10, 75.4 s per success | 10 of 10, 21.1 s per success |
| As the author, the ten placements of the loop | 9 of 10 | 10 of 10 |
| **As the author, fifty new placements** | **45 of 50** | **45 of 50** |
| Model calls while the file runs | 0 | 0 |

On this task the tests and the feedback closed the gap, so choosing the model you can host cost no quality. It is one run each, and [without the example in the prompt](#how-to-read-these-numbers) Claude is ahead again.

### Does it hold on placements the loop never saw?

The loop trains on ten placements, so the honest question is how the same file does on fifty new ones.

| Policy | The ten placements of the loop | Fifty new placements | Median time |
|---|---|---|---|
| The example in the prompt, with no model involved | 7 of 10 | 38 of 50 | 12.7 s |
| Written by Nemotron, reasoning off | 9 of 10 | 41 of 50 | 13.2 s |
| Written by Nemotron, default reasoning | 9 of 10 | 45 of 50 | 18.2 s |
| Written by Claude | 10 of 10 | 45 of 50 | 12.1 s |
| The baseline in [`policies/seed_policy.py`](policies/seed_policy.py), written outside the loop | 10 of 10 | 49 of 50 | 14.1 s |

### How often does the supervisor save the day?

The policy Nemotron wrote with reasoning off, on the same fifty new placements, once alone and once with the supervisor behind it:

| | Success | Model calls | LLM cost |
|---|---|---|---|
| The policy alone | 41 of 50 | 0 | $0 |
| **The policy with its supervisor** | **49 of 50** | 3.9 on average, in the 9 episodes that needed help | $0.017 per rescue attempt, $0.0031 spread over every episode |

The supervisor was called 9 times and finished the task 8 times. A takeover took 66.6 s at the median, on top of the time the policy had already used. The one it could not save ran out of its three minutes with the cube already in the gripper. All nine takeovers began with a policy that gave up by itself, eight times because the gripper had closed on nothing. A policy that crashes, hangs or is wrong about being done is covered by tests, not by a live run yet. The code and the result of every turn are in [`results/simulation/supervisor`](results/simulation/supervisor/takeovers.md).

### How to read these numbers

- **Simulation, except where it says physical arm.** The trials on the arm are few, with one object on one spot.
- **One run per row.** A model writes something different every time, so a second run gives different numbers.
- **The prompt contains an example.** It shows the file format with a simple attempt at this same task. On its own the example does not pass the 9 of 10 gate, and a test keeps it that way. What the loop adds is the distance from that row to the others. The live agent gets the skill descriptions and no example.
- **Ten placements are few.** A policy that scores 9 of 10 can be an 80 percent policy, as the second table shows. `caap run --seeds 30` buys a stricter gate for a longer wait.
- **"Default reasoning" is the setting CaaP ships with**, `reasoning_effort: low` in [`config/models.yaml`](config/models.yaml). "Off" is `none`.
- **Reasoning is a dial, not a virtue.** As an author, Nemotron needed 1.8 minutes and 8 calls with reasoning off, and 10.7 minutes and 13 calls with its default reasoning. Both reached 9 of 10. As a live agent it was the other way round: 6 of 10 with reasoning, 0 of 10 without. In the slower run, the version that passed came from the loop's fallback, where the logic is frozen and the model may change only the numbers.
- **The live agent's clock includes its thinking.** The policy's time is motion only, because there is nothing else.

<details>
<summary><b>Did the model write the policy, or was it in the prompt?</b> We removed the hint and ran it again</summary>

<br>

A fair question, because the prompt holds an example. So we replaced that example with one for a different task: hover over the bowl, touch nothing, go home. The descriptions of the skills and the rules stayed. Then the loop had to find out on its own how to pick something up.

| Coder | Attempts | Reached the gate | That file on fifty new placements |
|---|---|---|---|
| Claude Sonnet 5.5 | 1 | 1, with 10 of 10 at the second version | 49 of 50 |
| Nemotron 3.5 Super VL, reasoning off | 3 | 2, both with 9 of 10 | 41 of 50, both |
| Nemotron 3.5 Super VL, default reasoning | 1 | 0, it gave up after 12 versions | none |

So yes, a model can write this policy from the skill descriptions alone. With an open model it does not work every time. Five attempts are an indication, not a statistic. The runs and the exact change to the prompt are in [`results/simulation`](results/simulation#a-prompt-that-never-shows-this-task).

</details>

## Quickstart

You need Python 3.12 or newer and [uv](https://docs.astral.sh/uv/). CaaP was developed and tested on Windows 11. The simulation has no known ties to Windows, and nobody has tried it elsewhere yet.

```text
git clone https://github.com/rokbenko/caap
cd caap
uv venv -p 3.12
uv pip install -e ".[dev]"
```

Activate the environment, then look around without any key:

```text
caap ui demo                                                # what the terminal looks like
caap sim run policies/seed_policy.py                        # a baseline policy, ten placements
caap run --sim-only --coder stub --phases correctness       # the whole loop with an offline stub
```

Let a model write the policy. Copy `.env.example` to `.env`, add `NEBIUS_API_KEY`, and never commit that file:

```text
caap doctor                                                 # Python, packages, keys, endpoint
caap ping --role coder                                      # one call: latency, tokens, cost
caap run --sim-only --coder nemotron_super_vl_nebius:none   # write, test, revise, speed up
caap report --md --json-report                              # REPORT.md and report.json
```

Then ask the three questions from the results section yourself:

```text
caap sim run <policy> --seeds 50 --seed-start 100 --speed-scale 0.5     # new placements
caap baseline agent --backend sim --model nemotron_super_vl_nebius      # the model steers live
caap sim run <policy> --speed-scale 0.5 --supervisor auto               # failures get a supervisor
```

<details>
<summary><b>Every command</b></summary>

<br>

| Command | What it does |
|---|---|
| `caap doctor` | checks Python, packages, serial port, camera, API keys and the model endpoint |
| `caap ping` | makes one model call and prints latency, tokens and cost |
| `caap robot status`, `jog`, `home`, `teach`, `look` | reads and teaches the arm, always through the safety layer |
| `caap calib fixed`, `bg`, `spots` | one taped cube spot without vision, or a camera calibration with a measured error |
| `caap sim run` | runs a policy over random placements and marks it as validated. `--supervisor auto` lets a model finish what fails |
| `caap run` | the loop: write, simulate, real trials, speed |
| `caap real run` | runs a validated policy on the arm. It calls no model unless a trial fails and you press `s` for the supervisor |
| `caap baseline agent` | measures the live agent with the same model and skills |
| `caap report` | versions, success, time, tokens and dollars, plus the comparison |

Put `--json` or `--ui plain` before the command for scripts and logs, for example `caap --json report`.

</details>

## On a real arm

CaaP drives an **SO-101 follower arm** through [LeRobot](https://github.com/huggingface/lerobot), with one USB camera mounted on the arm. The real-arm path is written for Windows 11.

```text
uv pip install -e ".[real]"
caap robot status                                           # read-only, nothing moves
caap robot teach --name home                                # then look, bowl and check
caap calib fixed                                            # one taped cube spot, no vision needed
caap real run policies/seed_policy.py --trials 2            # half speed by default
caap run --coder nemotron_super_vl_nebius:none              # the full loop, with real trials
```

Read [docs/OPERATOR.md](docs/OPERATOR.md) first. It has the order of the first checks, the emergency stop test and the ruler test. [docs/RUNBOOK.md](docs/RUNBOOK.md) is the whole session from a taught arm to a report.

## Safety

Code from a language model is untrusted input, whoever made the model. It passes six walls before it reaches a motor, and a person stands next to the last one.

```mermaid
flowchart TD
    llm["Text from the LLM"] --> w1["1 · Allow-list. Only known names, no endless loops, no imports but math"]
    w1 --> w2["2 · Own process. No files, no network, no API keys, and a hard timeout"]
    w2 --> w3["3 · Eighteen skills. Nothing else can be called"]
    w3 --> w4["4 · plan(). Every motion is checked before it starts"]
    w4 --> w5["5 · Simulation gate. A file that never passed the simulator is refused"]
    w5 --> w6["6 · Safety layer. Joint limits, step limits, watchdogs, every control tick"]
    w6 --> arm(["Arm"])
    person["A person resets the scene, presses r, gives the verdict and can stop everything with Esc or Space"] --> w6

    classDef wall fill:#E0F2FE,stroke:#0369A1,color:#111111
    classDef human fill:#FFEDD5,stroke:#C2410C,color:#111111
    classDef risk fill:#FEE2E2,stroke:#B91C1C,color:#111111
    class w1,w2,w3,w4,w5,w6 wall
    class person human
    class llm risk
```

- **The sandbox was attacked on purpose.** [`tests/test_sandbox_redteam.py`](tests/test_sandbox_redteam.py) holds 165 tests, most of them attempts to escape, to flood or to lie to the host process.
- **An emergency stop holds, it never drops.** Esc or Space stops the motion and keeps the arm stiff. Torque is released only at the recorded rest pose. The power switch stays the real emergency stop.
- **No policy runs on the arm without a person.** `caap run` and `caap real run` refuse to touch the arm without a terminal, and every real trial waits for its own key press. No flag skips either.
- **The final policy makes no model call.** The same file gives the same decisions for the same measurements, and it can be read before it runs.
- **The supervisor skips wall 5, so a person stands in for it.** Its code is written on the spot and has never seen the simulator. It still passes the other five walls, moves at half speed at most, and starts on the real arm only after a person presses `s`, every single time. `--supervisor none` switches it off.
- **Failures are kept.** Every run writes its events, its episodes and the price of every model call, including the ones that went wrong.

## Models

| Role | Default | What it does |
|---|---|---|
| Coder | `nvidia/Nemotron-3.5-Super-VL` on Nebius Token Factory | writes and revises the policy, and reads the pictures |
| Judge | the same model | looks at the photos of a real trial and gives an opinion. The person decides |
| Supervisor | the same model, with its default reasoning | finishes an episode the policy could not finish, and says why it failed |
| Live agent | the same model | steers the arm in `caap baseline agent`, for comparison only |

Nemotron 3.5 Super VL has open weights under a [licence](https://openmdw.ai/license/1-1/) that allows commercial use, changes and hosting it yourself. It takes images, and costs $0.30 per million input tokens and $0.90 per million output tokens on Token Factory. A key suffix sets the reasoning effort, so `nemotron_super_vl_nebius:none` turns it off.

Any OpenAI-compatible endpoint works. Add the provider and the model to [`config/models.yaml`](config/models.yaml) and pass its key with `caap run --coder <key>`. A model you name is never swapped for another one silently. Closed models appear on this page for comparison only and are never the default.

### Keep everything in the building

The weights are [on Hugging Face](https://huggingface.co/nvidia/NVIDIA-Nemotron-3.5-Super-VL-120B-A12B-NVFP4), and NVIDIA lists a single GPU such as one H200 or one RTX PRO 6000 as enough for the 4-bit version. Serve it with vLLM, SGLang or NVIDIA NIM (the model card has the full command), then put two lines into `.env`:

```text
CAAP_ONLY_MODEL=nemotron_super_vl_local            # every role uses this one model
CAAP_LOCAL_BASE_URL=http://localhost:8000/v1       # or another machine in the building
```

`CAAP_ONLY_MODEL` is a lock, not a preference. The author, the judge, the supervisor and the live agent all use that model, no API key is needed, and every other endpoint is refused, also as a fallback and also when somebody passes another model by hand. [`tests/test_local_model.py`](tests/test_local_model.py) runs the whole loop with every key removed and every connection to another machine refused, and a policy comes out.

**What we have not done yet:** run the real model on a machine of our own. In that test a small stand-in server answers. The measured runs on this page used Nebius Token Factory, whose public list places this model in a region in the United States, and which stores inputs and outputs unless zero data retention is switched on. So our own test data did leave the building. Yours does not have to.

## Repository map

```text
caap/
  orchestrator.py                  the loop: correctness, real adaptation, speed
  prompts.py  llm.py  judge.py     what the model reads, how it is called, the vision opinion
  skills.py  kinematics.py         the 18 skills, inverse kinematics, plan() and its refusals
  sandbox.py  policy_host.py       the allow-list and the sandboxed process
  backend_sim.py  sim_runner.py    the MuJoCo scene with lag and a noisy camera
  backend_real.py  safety.py       the SO-101 through LeRobot, and the last wall before the motors
  real_runner.py  perception.py    real trials, the cube detector and the bowl check
  supervisor.py                    who takes over when the policy cannot finish
  agent_loop.py                    the live agent, for a fair comparison
  events.py  ui/  report.py        one event stream, the terminal, the reports
config/        models, limits, taught poses, camera, the task
policies/      a baseline policy written outside the loop
results/       the reports and policies behind the numbers on this page, simulation and physical arm
site/          the product page and the slides, plain HTML with the measured numbers in data.js
docs/          operator guide, runbook, frozen interfaces
tests/         more than 1,200 tests. None of them needs a robot, a key or a network
```

A new task is a new file in `config/` plus the skills it needs. The loop, the sandbox, the safety layer and the reports stay the same.

## Limits

- The trials on the real arm are few. The simulator was wrong about the time the jaws need and about soft objects, and it will be wrong about more.
- One task, one cube, one bowl in a known place.
- The camera rides on the arm, so the cube is measured once from above. There is no correction during the approach, and an error of about 5 mm remains.
- A grasp in the simulator is a geometric test, not a contact simulation.
- A policy cannot rethink its plan in the middle of an episode. It can retry what its code says, or stop and report. The supervisor can rethink, at the price of a model call per turn.
- A rescue is not a guarantee. The supervisor is a model that works on the spot, and it fails too.
- A frozen policy is only as good as the skills it calls. CaaP writes the program, not the skills.

## Roadmap

- The whole comparison on the physical arm, the live agent too, with the camera finding the object.
- A stricter gate with more placements, and held-out placements in every report.
- The supervisor's diagnosis as feedback for the next version of the policy, so the same rescue is never needed twice.
- A vision-language-action model as the supervisor.
- A second and a third task, to find out how much of the loop really carries over.
- RoboLab-120 with a held-out protocol, once its public leaderboard accepts submissions again.

## Credits and prior work

CaaP stands on other people's ideas. What it borrowed, and where it lives now:

| Idea | From | In this repository |
|---|---|---|
| A language model can write the policy as a program | [Code as Policies](https://arxiv.org/abs/2209.07753), Liang et al., 2022 | the whole approach |
| "Timed TCP waypoints with gripper commands, which the harness checks and executes, or refuses with the reason" | [Apple AMP1](https://apple-aiml-research.github.io/ml-amp/), 2026 | `plan()` and `execute()` |
| Smooth minimum-jerk timing, pictures instead of descriptions, a recovery skill, a notes file, reasoning effort as a dial | [Apple AMP1](https://arxiv.org/abs/2611.09892), 2026 | `kinematics.py`, `prompts.py`, `recover()`, `memory/notes.md`, `config/models.yaml` |
| Practise in simulation, then ask for a limited number of real trials | [Poke & Wiggle](https://pokeandwiggle.com/blog/agentic-robotics), 2026 | the budget of the loop |

**No Apple code is included.** The ideas are implemented from the published descriptions. The code-as-policy framing also owes to CaP-X.

Built on [LeRobot](https://github.com/huggingface/lerobot) for the arm, [MuJoCo](https://mujoco.org) and the SO-101 model of [MuJoCo Menagerie](https://github.com/google-deepmind/mujoco_menagerie) for the simulation, and the author's own [quackd](https://github.com/rokbenko/quackd) adapter for rest pose and torque handling. quackd existed before the hackathon and is used as a dependency.

CaaP was built at [Accel AI Innovate: Berlin](https://builderbase.com/event/accel-ai-innovate-berlin) on 2 December 2026, with Claude Code as the developer tool. The git log shows the day, commit by commit.

## License

[Apache 2.0](LICENSE)
