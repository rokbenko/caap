# Checklists: the 14:10 swap, the incognito test, the stage computer, the PDF fallback, table B

Paths used below (change them to yours): `$Caap` is the main caap repository, `$Run` the run folder that holds the real `report.json`, `$Site` the clone of the repository Lovable created (see step 12 of [README.md](README.md)), `$Url` the published address.

```powershell
$Caap = 'D:\Development\caap'           # any checkout that has scripts\make_media.ps1 (until it is merged: D:\Development\caap-wt-lovable)
$Run  = 'D:\Development\caap\runs\<YYYYmmdd-HHMMSS>'
$Site = 'D:\Development\caap-site'
$Url  = 'https://<name>.lovable.app'      # with fix-it F1 (HashRouter) the page addresses become $Url/#/slides and so on
```

## A. Before 14:10: be ready

- [ ] The site is published as **Public** with the fixture, and list C below has passed once (the banner is on, that is expected).
- [ ] GitHub sync is connected, `$Site` exists, and `git -C $Site status` is clean and on the synced branch.
- [ ] `& 'C:\ProgramData\chocolatey\bin\ffmpeg.exe' -version` prints a version.
- [ ] The raw recordings are saved: the final policy running on the arm (required) and the live-agent clip (optional).
- [ ] The real run exists in `$Run`, and the live-agent baseline has been measured (`caap baseline agent --episodes N --backend sim` or `real`, run by you; it makes table A). Without it `report.json` has `"agent": null` and the site shows no comparison A.
- [ ] You have decided about table B (the coder comparison): either you ran one `caap run --coder <key>` per model and will type the `bench` block (section F), or you skip it and the site says nothing about other coders.
- [ ] The main repository `rokbenko/caap` is public (slide 7 points to it).

## B. The 14:10 swap (about ten minutes)

Only one writer: do not prompt Lovable while you do this.

1. **Rebuild the report from the run's own files** (venv active). It reads `events.jsonl`, `episodes.jsonl` and `llm.jsonl`, takes the live-agent episodes from the newest sibling run folder that has them, and keeps a `bench` block that is already typed into `report.json`:
   ```powershell
   Set-Location $Caap
   caap report $Run --md --json-report
   ```
   Open `$Run\REPORT.md`: it is the human-readable copy of the same numbers.
2. **Check the real report before it goes anywhere.**
   ```powershell
   $r = Get-Content -Raw -Encoding UTF8 "$Run\report.json" | ConvertFrom-Json
   "schema=$($r.schema)  illustrative=$($r.illustrative)  generated_at=$($r.generated_at)"
   if ($r.illustrative) { throw 'report.json is still marked illustrative: use the real run.' }
   if ($r.schema -ne 1) { Write-Warning 'schema is not 1: check caap/report_schema.py' }
   if ($r.policy.llm_calls -ne 0) { Write-Warning 'policy.llm_calls is not 0: the headline claim would be false' }
   if (-not $r.agent)   { Write-Warning 'agent is null: no comparison A, no speed multiple on the site' }
   if (-not $r.compare) { Write-Warning 'compare is null: the speed multiple and break-even are hidden' }
   if (-not $r.bench)   { Write-Warning 'bench is null: no table B and no no-model baseline (fine if you ran one coder and did not type seed_policy)' }
   if (-not $r.supervisor) { Write-Warning 'supervisor is null: no takeover is recorded in this run folder, so the site shows no supervisor card (fine if none was needed)' }
   $r.notes | ForEach-Object { "note: $_" }
   ```
   A warning about a missing section is not an error (the site hides it), but decide whether you are happy to pitch without it. The notes are shown in the site footer, so read them.
3. **Bring the clone up to date.** `git -C $Site pull --ff-only`
4. **Copy the report.** `Copy-Item "$Run\report.json" "$Site\public\data\report.json" -Force`
5. **Make the videos** (writes `<name>.mp4` and `<name>.jpg` straight into the site):
   ```powershell
   $Make = "$Caap\scripts\make_media.ps1"
   powershell -NoProfile -ExecutionPolicy Bypass -File $Make -In 'D:\recordings\final_policy_run.mp4' -Name policy_run -OutDir "$Site\public\media" -Force
   powershell -NoProfile -ExecutionPolicy Bypass -File $Make -In 'D:\recordings\agent_clip.mp4'      -Name agent_clip -OutDir "$Site\public\media" -Force   # optional
   ```
   The names must be exactly `policy_run` and `agent_clip` (lowercase). Watch the size line: above 10 MB it still works, above 25 MB the script warns; re-run with `-Crf 28` if needed. Open both MP4 files locally once and check they play.
6. **Commit and push.**
   ```powershell
   git -C $Site add public/data/report.json public/media
   git -C $Site commit -m "Real run data and media"
   git -C $Site push
   ```
   Do not commit videos to the main caap repository: `media/` and `runs/` are git-ignored there on purpose.
7. **Wait for Lovable to take the commit.** Open the project, **Project settings**, **Git**: the new commit should appear. If it says "GitHub is N commits ahead of Lovable", push one more commit to the synced branch: `git -C $Site commit --allow-empty -m "Trigger Lovable sync"` then `git -C $Site push`.
8. **Publish.** Click **Publish**, then **Publish changes** (a dot on the Publish button means there are changes that are not live). Do this in the dialog, not through the chat.
9. **Verify the live files** (a missing file on a single-page site often answers 200 with text/html, so check the content type):
   ```powershell
   (Invoke-RestMethod "$Url/data/report.json?x=$(Get-Random)").illustrative         # must print False
   foreach ($f in 'policy_run.mp4','policy_run.jpg','agent_clip.mp4','agent_clip.jpg') {
     try { $h = Invoke-WebRequest -UseBasicParsing -Method Head "$Url/media/$f"; '{0,-16} {1} {2}' -f $f, $h.StatusCode, $h.Headers['Content-Type'] }
     catch { '{0,-16} MISSING' -f $f } }
   ```
   Expect `video/mp4` and `image/jpeg`; `text/html` means the file is not there.
10. **Print the numbers you will quote** and compare five of them with what the pages show (speed multiple, seconds per episode for both, cost per 1,000 episodes, break-even, sim and real successes):
    ```powershell
    function Flatten($o, $p = '') {
      foreach ($n in $o.PSObject.Properties) {
        $k = if ($p) { "$p.$($n.Name)" } else { $n.Name }; $v = $n.Value
        if ($v -is [pscustomobject]) { Flatten $v $k }
        elseif ($v -is [System.Array]) { for ($i = 0; $i -lt $v.Count; $i++) { if ($v[$i] -is [pscustomobject]) { Flatten $v[$i] "$k[$i]" } else { "$k[$i] = $($v[$i])" } } }
        else { "$k = $v" } } }
    Flatten $r | Where-Object { $_ -match '^(policy|agent|compare|bench|supervisor|synthesis)\.(?!versions|rows)' }
    ```
11. **Run list C** in an incognito window on the live address. The amber banner must be gone.
12. **Then** fill the form from COPY.md section 6 (delete the ONLY IF paragraphs that your data does not support).

**Rollback if the swap breaks the site.** `git -C $Site revert --no-edit HEAD` then `git -C $Site push`, wait for the sync, **Publish changes**. Or restore the previous version in Lovable's version history. A site with the illustrative fixture and its banner is better than a broken site.

## C. Incognito test (run it on every publish: dry-run, after the swap at 14:25, again at 15:00)

Open a new incognito window (Ctrl+Shift+N) and paste the address. Do not use the Lovable editor in that window; you must not be logged in.

- [ ] `/` loads with no login prompt and no cookie banner. The first words are the problem.
- [ ] Before the swap the amber banner "ILLUSTRATIVE DATA: layout preview, not results" is on `/`, `/run`, `/results` and inside the slides. After the swap it is **gone** everywhere.
- [ ] The numbers on `/` and `/results` match `report.json` (spot-check five, step B10).
- [ ] Both videos show their poster before play. Click play: they play, muted, with controls. Nothing starts by itself.
- [ ] `/run`: the cards are all there, **Play replay** reveals them one by one, **Show all** restores them.
- [ ] `/results`: table A renders and the better value of a row is marked; the projection (if any) is labelled "PROJECTION, NOT MEASURED". Table B and the no-model row appear only if the report holds them, and with no table B nothing on any page mentions other coders or closed models. The supervisor card appears only if the report holds `supervisor`.
- [ ] Open `/slides` **directly in a fresh tab** (a deep link). It must load, not 404. Press reload: still there.
- [ ] Click once on the slide, then right arrow six times: seven slides, each with its criterion chip. Left arrow goes back. `1` to `7` jump.
- [ ] `F` goes fullscreen and `Esc` leaves it. `N` shows the notes below the slide, with the times. `T` shows a 5:00 timer; `R` resets it. `V` plays the videos on slide 3. `P` replays the iterations on slide 3. `?` shows the help.
- [ ] `/slides?s=4` opens slide 4 and keeps it on reload.
- [ ] Slide 5 rests on what the report holds: table A on the left; table B or the no-model card on the right, or nothing there. The supervisor row under both sides is there only if the report holds `supervisor`.
- [ ] `/slides?print=1`, Ctrl+P: the preview shows exactly seven pages, dark background kept, no controls.
- [ ] `/?data=nulls` and `/?data=seedonly` behave (optional once the real data is in): sections hide with no zeros. `/results?data=supervisor` shows the supervisor card with dummy values and the amber banner.
- [ ] No mixed content: the padlock is normal, and DevTools Console shows no red errors and no "mixed content" warnings. In the Network tab every request is same-origin (apart from anything Lovable adds itself; note what it is).
- [ ] Offline fonts: in DevTools, Network, tick Offline, reload `/slides`: the page and fonts still render (the fonts are bundled).
- [ ] External links (sources, repository) open in a new tab.
- [ ] On your phone (mobile data, not the venue Wi-Fi): `/`, `/results` and `/slides` are readable; `/slides` shows the list of slides with notes.
- [ ] The Lovable badge, if shown, does not cover anything (the bottom-right corner of each slide is empty on purpose).

## D. Stage-computer risks

The pitch is five minutes, opened on the stage computer from the public link (nobody uses their own laptop). Test on the same kind of machine if you can.

| Risk | What to do |
|---|---|
| Video autoplay is blocked | Nothing autoplays by design. Press `V` (a key press counts as a user gesture) or click play once. Run through both clips before the session starts. |
| Fonts not available offline | They are bundled with the site, not fetched. Verify with the Offline test in list C. |
| Different screen sizes (1920x1080, 1366x768, 16:10, 4:3) | The slide is a fixed 1920x1080 canvas scaled to fit, so only the bars around it change. Check 1366x768 and 1920x1080 in Chrome DevTools device mode or Windows display settings; look for cropping and for text too small to read from the back. |
| The Back button, a mouse back button or a trackpad swipe leaves the deck | The slide number lives in the address (`?s=n`) and slide changes add no history entries. If you leave by accident press Forward (Alt+Right); you return to the same slide. Use fullscreen (`F`) to lose the address bar. |
| Keys do nothing | Click once on the slide so the page has focus. A clicker that sends PageDown and PageUp works. Do not hold Ctrl, Alt or Cmd. |
| A different browser | The deck is plain web code; Chrome and Edge are the safest. If the stage computer has only one browser, test it there. |
| Venue Wi-Fi is flaky | Open the deck ten minutes early, step through all seven slides and play both clips once so they are cached. Keep the PDF (section E) on a USB stick and on your phone. |
| Sleep, screen saver, notifications | Turn them off or press a key now and then; fullscreen helps. |
| Page zoom is not 100% | Press Ctrl+0. |
| Stale cache after the swap | Hard refresh (Ctrl+Shift+R) or use a fresh incognito window. |
| The speaker notes are visible to the room | `N` shows them on the same screen the audience sees. Use them only on a second screen or read them from your phone (`/slides` on a phone shows each slide followed by its notes). |
| The clock | `T` shows 5:00 counting down. The plan's windows: slide 2 starts at 0:40, 3 at 1:10, 4 at 2:40, 5 at 3:20, 6 at 4:10, 7 at 4:35. |
| Nothing works at all | The fallback ladder: the hosted replay (`/run`), then the recorded arm clip, then the PDF. |

## E. PDF backup and fallback

The PDF is the last rung of the fallback ladder. Make it after the swap, because the deck prints whatever the data says.

1. **With Chrome (you can see the result).** Open `$Url/slides?print=1`, wait for it to load, press Ctrl+P. Destination **Save as PDF**; leave the paper size as the page sets it; margins **None**; tick **Background graphics**; scale 100. The result must have **7 pages**, one slide each, dark background, no controls, each video replaced by its poster image.
2. **Or from the command line** (it needs the page to finish loading its data, hence the virtual-time budget; always open the PDF and check it):
   ```powershell
   & 'C:\Program Files\Google\Chrome\Application\chrome.exe' --headless=new --disable-gpu --no-pdf-header-footer --virtual-time-budget=20000 `
       --print-to-pdf="$Site\public\media\caap-slides.pdf" "$Url/slides?print=1"
   ```
   I tested this command (Chrome 158 here) on a local page that uses the same print rules (`@page { size: 1920px 1080px }`, one section per page): it produced seven 1920x1080 pages. I could not test it against the real site.
3. **Keep copies.** One in `$Site\public\media\caap-slides.pdf` (commit, push, **Publish changes**: the deck's help overlay links to `/media/caap-slides.pdf`), one on the stage computer's desktop or a USB stick, one on your phone.
4. **If a video does not show in the PDF**, the poster image was missing: check `/media/policy_run.jpg` (step B9).

## F. Table B: typing the `bench` block by hand (optional)

Table B ("coders compared") and the no-model baseline exist only if `report.json` carries a `bench` block. `caap report` does not compute one from a single run: coders are compared by running `caap run --coder <key>` once per model, and you copy the numbers from those runs. `caap report` keeps a `bench` block that is already in the run's `report.json` when it rebuilds (and adds the note "bench table kept from the existing report.json"); it also reads a `bench.json` next to the run, which holds the same object without the outer `"bench":`.

If you ran only one coder, skip the rows. You can still type just `seed_policy` to show the no-model baseline, or nothing at all: the site then shows table A only and never mentions other coders or closed models.

**Rules (so that the table is honest)**

1. Same task, same flags and same commit for every row, for example `caap run --task pick_place_bowl --sim-only --phases correctness,speed --coder <key>` with the same `--max-iters` and `--speed-iters`, at the same `git rev-parse --short HEAD`. A run with real trials is not comparable with one without.
2. Every number is read from a file (the fields below). Never estimate. A value you do not have stays `null`; the site then shows "n/a".
3. A run that failed stays in the table with `"passed": 0` and its real numbers. Never delete a bad row.

**Steps**

1. Run `caap run ... --coder <key>` once per model. Then `caap report <run dir> --md --json-report` for each, so every run folder has `report.json` and `llm.jsonl`.
2. Run `caap sim run policies/seed_policy.py` and read its last line: `success S/T (..%)  median time X s`.
3. Open the headline run's `$Run\report.json`, find `"bench": null` and replace it with the skeleton below, one object per coder in `rows`. Fill each `null` from the table; JSON wants numbers unquoted, `true`/`false` unquoted, strings quoted.
   ```json
   "bench": {
     "rows": [
       {
         "model_key": null, "open_weights": null, "runs": null, "passed": null,
         "median_iters": null, "median_minutes": null, "usd_per_policy": null, "median_latency_s": null,
         "final_sim_success_median": null, "final_cycle_s_median": null, "reasoning": null, "notes": ""
       }
     ],
     "seed_policy": { "success": null, "total": null, "cycle_s": null },
     "protocol": { "seeds": null, "phases": null, "sim_only": null, "runs_per_model": null, "commit": null }
   }
   ```
4. Rebuild with `caap report $Run --md --json-report`, open `REPORT.md` (section "B. Open vs closed coders") and check your rows. Then validate and copy as in section B.

**Where each field comes from.** `R` is that coder's own `runs\<ts>\report.json`, `L` its `llm.jsonl`.

| Field (`BenchRow` in `caap/report_schema.py`) | Value | Read it from |
|---|---|---|
| `model_key` | the key you passed to `--coder` (string) | `R.task.coder` |
| `open_weights` | `true` or `false` | `config/models.yaml`, also `R.models[]` |
| `runs` | `1`, or the number of runs you did with this coder | you |
| `passed` | `1` if the final policy cleared the sim gate (`R.policy.sim_success` at least 90% of `R.policy.sim_total`, that is 9 of 10), else `0` | `R.policy` |
| `median_iters` | the number of the first version that cleared the gate; `null` if none did | `R.synthesis.versions[]` |
| `median_minutes` | `R.synthesis.minutes` (the whole run, so every row must have used the same phases) | `R.synthesis` |
| `usd_per_policy` | `R.synthesis.usd` | `R.synthesis` |
| `median_latency_s` | the median `latency_s` of the successful coder calls | `L`, snippet below |
| `final_sim_success_median` | `R.policy.sim_success` | `R.policy` |
| `final_cycle_s_median` | `R.policy.median_time_s` | `R.policy` |
| `reasoning` | the reasoning effort that coder used (string), or `null` if the model has none | `reasoning.code` of that key in `config/models.yaml` |
| `notes` | one plain sentence about anything unusual, or `""` | you |
| `seed_policy.success`, `.total`, `.cycle_s` | S, T and X from the seed policy's last line | `caap sim run policies/seed_policy.py` |
| `protocol.seeds` | `R.policy.sim_total` | `R.policy` |
| `protocol.phases`, `.sim_only` | the flags you passed (string, true or false) | your command lines |
| `protocol.runs_per_model` | `1` unless you repeated runs | you |
| `protocol.commit` | `git rev-parse --short HEAD`, the same for every row | git |

```powershell
# median latency of the successful coder calls of one run ($RunB = that coder's run folder)
$v = Get-Content "$RunB\llm.jsonl" | ForEach-Object { $_ | ConvertFrom-Json } | Where-Object { $_.role -eq 'coder' -and $_.ok } | ForEach-Object { [double]$_.latency_s } | Sort-Object
if ($v.Count) { $m = [int][math]::Floor($v.Count / 2); if ($v.Count % 2) { $v[$m] } else { ($v[$m - 1] + $v[$m]) / 2 } }
```

```powershell
# read the typed block back: invalid JSON throws here, and a field you forgot shows as empty
$r = Get-Content -Raw -Encoding UTF8 "$Run\report.json" | ConvertFrom-Json
$r.bench.rows | Format-Table model_key, open_weights, runs, passed, median_iters, median_minutes, usd_per_policy, median_latency_s, final_sim_success_median, final_cycle_s_median, reasoning -AutoSize
$r.bench.seed_policy; $r.bench.protocol
$r.models | Format-Table key, open_weights, role -AutoSize     # the closed coder should now be listed with role "bench baseline"
```

## G. The day's model totals for form answer D2

`{manual.llm_calls}`, `{manual.llm_tokens}` and `{manual.llm_usd}` are the whole day, not one run. This sums every `llm.jsonl` under `runs\` (synthesis, agent baseline, takeovers, comparison runs). Cross-check the dollars with the Token Factory console usage page.

```powershell
Get-ChildItem "$Caap\runs" -Recurse -Filter llm.jsonl | ForEach-Object { Get-Content $_.FullName } | Where-Object { $_.Trim() } | ForEach-Object { $_ | ConvertFrom-Json } |
  Group-Object model_key | ForEach-Object {
    [pscustomobject]@{ model = $_.Name; calls = $_.Count; tokens_in = ($_.Group | Measure-Object tokens_in -Sum).Sum
                       tokens_out = ($_.Group | Measure-Object tokens_out -Sum).Sum; usd = [math]::Round(($_.Group | Measure-Object usd -Sum).Sum, 4) } } | Format-Table -AutoSize
```
