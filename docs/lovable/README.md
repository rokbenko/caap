# Lovable pack: build the hosted product page and the pitch deck

**What this is.** A paste-ready prompt pack for [Lovable](https://lovable.dev) (an AI app builder that publishes public `*.lovable.app` sites). Pasting four blocks, in order, produces one small static website with four routes. **This site is the live product link** for the submission form.

| Route | What it is |
|---|---|
| `/` | the product page (problem first, then proof, models, guardrails, company) |
| `/run` | the replay viewer (one card per policy version) |
| `/results` | table A (live agent vs frozen policy) and, only if `report.json` carries a `bench` block, the coder comparison (table B) and the no-model baseline. A supervisor card shows only if an episode was taken over |
| `/slides` | the 7-slide, 5-minute pitch deck with speaker notes, timer and a print view |

Every number on the site is read at runtime from `/data/report.json` (the schema in `caap/report_schema.py`, written by `caap report --json-report`). Until the real run exists it holds the illustrative fixture, and every route says so in an amber banner. At 14:10 you swap in the real file and the real videos (see [CHECKLIST.md](CHECKLIST.md)).

**What shows depends on what the report holds.** With no `agent` there is no comparison A; with no `bench` block there is no table B, no no-model baseline and not a word about other coders or closed models. With no `supervisor` block (no episode was taken over) there is no supervisor card. Slide 5 and form answer D3 follow the same rule. The table is in [COPY.md](COPY.md) section 0.

| File | Use |
|---|---|
| [PROMPT.md](PROMPT.md) | the blocks to paste: A, Instructions, B, C, D, plus fix-it snippets |
| [COPY.md](COPY.md) | all page and slide copy with `{bindings}`, the Q&A cheat sheet, the form answers |
| [CHECKLIST.md](CHECKLIST.md) | the 14:10 swap, the incognito test, stage-computer risks, the PDF fallback, how to type the `bench` block |
| `scripts/make_media.ps1` | turns a screen or phone recording into the site's MP4 and poster |

## Who does what

| Task | You (browser) | Claude Code (the synced repo) |
|---|---|---|
| Create the Lovable project, paste the blocks, accept or reject each build | yes | cannot operate Lovable |
| Publish, and set the site to Public | yes | no |
| Connect GitHub sync | yes | no |
| Run the coders and the agent baseline (`caap run --coder`, `caap baseline agent`) | yes (agents never touch the arm) | no |
| Type the `bench` block from the run reports (CHECKLIST section F), only if you want table B | decide | yes, from the numbers in the run files |
| 14:10 swap: rebuild the report, copy `report.json`, run `make_media.ps1`, commit, push | start it | yes |
| Click **Publish changes** after the swap | yes | no |
| Small copy fixes (edit `src/content/site.ts` or `slides.ts`) | decide | yes |
| Layout or behaviour changes | paste a prompt in Lovable | avoid |
| PDF backup | Chrome print | can run the headless command |
| Fill and submit the form | yes | drafts the answers from COPY.md |

**One writer at a time.** Lovable's GitHub sync is two-way but does not merge. If Lovable and GitHub both change before they sync, Lovable's docs say the next sync from GitHub replaces Lovable's version (it saves a backup the project owner can restore). So after the GitHub connection exists, either you prompt Lovable or Claude Code pushes commits, never both within the same few minutes. After each push, wait until Lovable shows the commit before you prompt it again.

## Before you start

- A Lovable account with credits. Do not use the chat to publish: publishing from the dialog is free, asking the chat to publish consumes credits (Lovable docs).
- Your GitHub login (`rokbenko`) and the `gh` CLI, already logged in on this PC (plan section 5).
- Chrome, and ffmpeg at `C:\ProgramData\chocolatey\bin\ffmpeg.exe` (checked: present).
- [PROMPT.md](PROMPT.md) open in a viewer with a copy button on code blocks (GitHub or the VS Code preview), and [COPY.md](COPY.md) for later.
- Lovable's labels change. The ones below come from its public documentation as read on 2 Dec 2026: **Publish** (top right, next to **Share**), **Project settings**, **Instructions**, **Git**, **Add connection**, **Connect**, **Publish changes**. If a label differs, look for the nearest equivalent.

## Procedure

Do A to D in one sitting, publish, and connect GitHub before you go back to the arm work. Each block builds in a few minutes (I could not measure it), and everything after that waits for 14:10.

1. **Create the project with Block A.** Go to lovable.dev, sign in, and paste Block A (everything inside its four-backtick fence in PROMPT.md) into the big prompt box on the home page. Send it. Wait until the preview stops changing and Lovable posts its summary. If the box refuses the whole block, paste only the part above the line `----- SPLIT -----`, then send the rest as a second message that starts "Continue the same step. Create exactly these files:".
2. **Check A.** Run the "Check after build (A)" list in PROMPT.md. If something fails, paste the matching fix-it snippet (F1 to F6, end of PROMPT.md). Do not click a generic "Try to fix" button repeatedly: it tends to rewrite more than it should.
3. **Set the project Instructions.** Open **Project settings**, then **Instructions**, and paste the "Instructions" text from PROMPT.md. Lovable always includes them in context and allows up to 10,000 characters (the text is about a quarter of that). They keep every later edit honest.
4. **Block B.** Paste it into the chat, wait, run "Check after build (B)". With the fixture you should see 12.1x, 7.9 s, 0 and 10/10 in the proof tiles. Those are illustrative; the banner says so.
5. **Block C.** Paste it, wait, run "Check after build (C)": click once on `/slides`, press the right arrow six times, press F, N, T and ?.
6. **Block D.** Paste it. Lovable answers with a PASS or FAIL table. For each FAIL use the matching fix-it snippet. Do not accept PASS claims you cannot see: open the page.
7. **Bookmark each accepted version.** After A, B, C and D are accepted, bookmark that version in Lovable's version history (its docs recommend bookmarking working milestones) so you can restore it.
8. **Review as a judge would** (10 minutes, on desktop and at phone width):
   - The first thing `/` says is the problem, not the technology.
   - Every mention of the customer or willingness to pay carries "Hypothesis, not validated".
   - Closed models, where the data holds one, are labelled "Closed: benchmark baseline only".
   - Apple's AMP1 and Poke & Wiggle are credited as inspiration, with "No Apple code is included".
   - RoboLab-120 appears only as a roadmap line.
   - No stock photos, logos, testimonials or customer names; every external number has a linked source.
   - The amber banner is on `/`, `/run`, `/results` and (inside the stage) `/slides`.
9. **Publish.** Click **Publish** (top right). The **Website URL** field suggests a `*.lovable.app` address based on the project; edit it to something short if you like. Open the visibility row and choose **Public** ("anyone with the URL can visit"; on Free and Pro it is the default). Click **Publish**; the dialog says "Your website is live." Copy the address. Only this setting matters to judges: the separate "project access" setting only controls who can open the project in the editor.
10. **Incognito test.** Run list C in [CHECKLIST.md](CHECKLIST.md) on the published address, in an incognito window. If `/slides` gives a 404 when opened directly, paste fix-it **F1** (HashRouter) and republish; then every public address is `https://<name>.lovable.app/#/slides` and so on.
11. **Connect GitHub.** **Project settings**, **Git**, **GitHub**, **Add connection**, **Add account**; in the GitHub popup choose `rokbenko` and **Install & Authorize** (allow popups if nothing opens). Back in **Git**, click **Connect** next to the account. Lovable creates a private repository (that is fine; the site does not need it to be public) and starts two-way sync on its default branch (usually `main`). Do not delete the repository (that stops the sync); renaming is fine.
12. **Clone it for Claude Code.** Find the repository name on the same screen, or run `gh repo list rokbenko --limit 5`. Then:
    ```powershell
    gh repo clone rokbenko/<repo-name> D:\Development\caap-site
    ```
    Tell the Claude Code session the folder. From now on the one-writer rule applies.
13. **Idle until 14:10, then swap.** Follow section B of [CHECKLIST.md](CHECKLIST.md): rebuild the report (`caap report <run dir> --md --json-report`), copy `runs\<ts>\report.json` to `public\data\report.json`, make the videos with `scripts\make_media.ps1`, commit and push, wait for Lovable to show the commit, click **Publish**, **Publish changes**, run the incognito list again. The banner disappears because the real report says `"illustrative": false`. If you want table B, type the `bench` block first (section F of the checklist, with the rule that every number comes from a run's own files).
14. **PDF backup.** Section E of the checklist. Keep one copy on the stage computer's desktop or a USB stick and one at `/media/caap-slides.pdf` on the site (the help overlay of the deck links to it).
15. **Fill the form** from [COPY.md](COPY.md) section 6 (14:25 to 14:45): live product link is the site address, pitch slides link is `/slides`. Replace every `{binding}` with the real value, delete the ONLY IF paragraphs that your report does not support, and never paste a number from the fixture.

## Things Lovable does that you should know

- Publishing needs no credits; chat messages do. I could not verify how many credits one block costs.
- A published site on a free plan can show an "Edit with Lovable" badge. Hiding it (**Project settings**, **Publishing**, **Hide Lovable badge**) needs a Pro plan or above. The deck keeps the bottom-right corner of every slide empty for this reason.
- Lovable cannot edit a file over 10 MB. Videos still sync from GitHub, but keep them under about 10 MB if you can (`make_media.ps1` tells you).
- GitHub rejects files over 100 MB. The sync only follows one branch (the default). If a push does not appear in Lovable, the docs say to push any new commit to that branch, for example `git commit --allow-empty -m "Trigger Lovable sync"`.
- The repository Lovable creates is separate from `rokbenko/caap`. It is private by default, which is fine. The main repository must be public by the pitch (slide 7 says so).

## If something goes wrong

| Symptom | Do this |
|---|---|
| Lovable shows a plan or asks questions instead of building | Reply: "Proceed with your best judgement and follow the prompt exactly. Do not ask questions." |
| A block is refused as too long | Use the SPLIT line (see step 1) |
| Console errors | Fix-it F3 |
| `/slides` or `/run` gives a 404 on a fresh load of the published site | Fix-it F1 |
| A section shows 0, "undefined" or "NaN" | Fix-it F4 |
| A video shows the placeholder though the file is in `public/media` | Fix-it F5 (check the exact lowercase name) |
| The slide is cropped at 1366x768 | Fix-it F6 |
| Lovable rewrote copy you did not ask it to | Restore `src/content/site.ts` or `slides.ts` from version history, or have Claude Code restore it from git |
| Lovable says GitHub is "N commits ahead" | Push one more commit (an empty one is fine) to the synced branch |
| Lovable says the branches "have diverged" | Stop editing on one side; the next sync from GitHub replaces Lovable's version; the project owner can restore Lovable's backup |
| The page says nothing about the agent comparison | `report.json` has `"agent": null`: run `caap baseline agent` and rebuild the report (CHECKLIST section B, step 1) |
| The site was built before this pack knew the supervisor | Fix-it F7 |

## Settled with the owner (2 Dec 2026)

- Speaker notes and form answers say "I" (solo build).
- The Lovable disclosure stays in the copy (credits, models section, slide 4) and in form answer D2: the page and the slides were generated with Lovable, and I cannot see which models Lovable calls.
- The Lovable site is the live product link.
- A private Lovable repository is fine.

## Optional: the Ask line on slide 7

Slide 7 ends with "Ask: short conversations with automation integrators to test this hypothesis." It is my suggestion, not from the plan, and it is optional. To remove it, delete the `ask:` line in `src/content/slides.ts` (it has a comment above it) or have Claude Code do it; nothing else refers to it, and the speaker notes do not mention it.

## What I could not verify

- How Lovable behaves with these exact prompts (I cannot operate Lovable). The prompts were written against Lovable's documented stack (React, Vite, TypeScript, Tailwind, shadcn/ui), and the code files in them were compiled with TypeScript in strict mode and unit-tested against the fixture, including the cases with no `agent`, no `bench`, only a no-model row, only open-weights rows, and with and without a `supervisor`.
- Whether `*.lovable.app` serves deep links such as `/slides` on a fresh load (it should for a single-page app; the incognito test and fix-it F1 cover it).
- The IFR PDF text (see the facts table in COPY.md); the other two external facts were read at their sources.
- A real `report.json` with real agent rows: the agent limits on the page (`agent.rows[0].notes.max_turns` and `wall_cap_s`) are read from `caap/agent_loop.py`, which writes them into every agent episode, but I have not seen a real report yet. The same goes for a real `supervisor` block (`caap/report.py`).
