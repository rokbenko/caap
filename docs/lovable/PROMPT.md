# Lovable prompt pack for the CaaP site and pitch deck

Paste the blocks into Lovable in this order: **A**, then **Instructions**, then **B**, **C**, **D**. Wait for each build to finish and run its "Check after build" list before the next paste. The operator procedure (who clicks what, publishing, the 14:10 swap) is in [README.md](README.md). All page and slide copy is explained in [COPY.md](COPY.md).

How to read this file:

- Each paste-block sits inside a four-backtick fence. Copy everything inside the fence (the GitHub copy button does this) and paste it into the Lovable chat as one message.
- Each block is self-contained: it says what to build, what not to build, and when it is done. Lovable is told not to ask questions, so the pack works unattended.
- Word counts: the instruction text of each block is about 400 to 1,000 words (exact counts in the table below). Blocks A, B and C also carry **files** that Lovable must create verbatim (the data contract, the fixture, the binding helper and the page and slide copy). Those files are code and data, not instructions, and they are counted separately in the table below. The code files were compiled with TypeScript in strict mode and unit-tested against the fixture before they went into this pack.
- If Lovable refuses a block as too long, each long block has a line `----- SPLIT -----`. Send everything above it first, then send everything below it as a second message that starts with "Continue the same step. Create exactly these files:".
- Lovable's labels change over time. The labels used in README.md were taken from Lovable's public documentation on 2 Dec 2026.

| Block | Instruction words | File words (code and data) | Characters in the whole block |
|---|---|---|---|
| A | 846 | 2,548 | 27,151 |
| Instructions | 390 | none | 2,607 |
| B | 999 | 2,068 | 22,568 |
| C | 872 | 1,397 | 16,915 |
| D | 541 | none | 3,672 |

---

## Block A: scaffold, design system, data layer, fixture

Paste this into the big prompt box on the Lovable home page. It creates the project.

````text
Build the first step of a static website called CaaP ("Code as a Policy"): the product page and the 5-minute pitch deck of a hackathon project in which an LLM writes, tests and revises one Python policy for a robot arm, and the final policy runs with no LLM at all. This step creates only the scaffold, the design system and the data layer. Pages get their real content in later steps. Do not ask questions: follow every rule below and list your assumptions at the end of your reply.

STACK AND LIMITS
Use the Lovable default (React, Vite, TypeScript, Tailwind, shadcn/ui, React Router with BrowserRouter). Frontend only. Do NOT add a backend, Supabase, authentication, login, database, analytics, tracking, cookie banner, external API, CDN script or web-font link. Dark theme only. Nothing essential may depend on localStorage, sessionStorage or cookies, because the site must work in a private window.

DESIGN SYSTEM (define the colours as CSS variables, convert them to the HSL values that the shadcn theme variables --background, --foreground, --card, --muted, --border, --primary and --ring use in src/index.css, and mirror them as Tailwind tokens, so every shadcn component follows the palette)
- Colours: --bg #0B0D10, --surface #12161B, --surface-2 #181D24, --border #252C35, --text #E8ECF1, --muted #9AA6B2, --accent #76B900. The accent is the ONLY accent: key numbers, primary buttons, focus rings, the winning value. Status colours are allowed only for status marks that also carry an icon and a label: amber #F5B83D (warning, illustrative data) and coral #FF5A50 (failed, refused).
- Type: Inter for text and JetBrains Mono for numbers, code and ids, both self-hosted through the npm packages @fontsource-variable/inter and @fontsource-variable/jetbrains-mono (imported in main.tsx), with system fonts as fallback. Visual direction: a calm, technical, spacious developer-tool look, readable from the back of a room (near-black surfaces, thin borders, one green accent, monospace numbers). Large type: body 18-20px, h1 clamp(40px, 6vw, 72px), content max-width 1120px, 8px spacing grid, 96px between sections, radius 12px, 1px borders, no heavy shadows, no gradients.
- Components in src/components/kit: Section (small uppercase label, title, children), Card, Chip, Stat (large mono number, label, muted details), SimBar (n of m segments, 2px gaps, 4px rounded ends), Sparkline (plain SVG), DataTable (sticky header, tabular numbers, scrolls horizontally inside its own container, a null cell shows "n/a"), VideoPlayer, Banner. Draw every chart with plain SVG or CSS. Do NOT add a chart library.
- Motion: opacity and transform only, 150-200ms, none under prefers-reduced-motion. Visible focus ring in the accent. Contrast AA or better. No stock photos, logos, testimonials, customer names or emoji.

ROUTES
/ Product, /run Replay, /results Results, /slides Deck, and * NotFound with a link home. For now each page shows only its title and the line "Built in the next step". Top nav: wordmark "CaaP", links Product, Replay, Results, Slides, and a GitHub link to https://github.com/rokbenko/caap (new tab, rel="noopener noreferrer"). On /slides the global nav, banner and footer are hidden (the slides step draws its own banner inside the slide stage).

DATA LAYER (create exactly the files in the FILES section)
- public/data/report.json is the single source of every number. Never import it statically; always fetch it at runtime.
- loadReport() in src/lib/report.ts fetches with cache "no-store" and a ?t=timestamp parameter. A non-OK status, a text/html content type (dev servers answer a missing file with index.html) or invalid JSON counts as "missing". The query parameter ?data=<name> loads /data/report.<name>.json instead (QA only).
- ReportProvider (React context at the app root) loads once and exposes useReport() returning { status: "loading" | "ready" | "error", report, error, reload }. Loading shows calm skeleton lines. Error shows a panel "Report data could not be loaded" with the URL tried and a Retry button. Never render numbers while loading or on error.
- A section renders only when its helper in src/lib/availability.ts is true; otherwise it disappears completely: no heading, no zeros, no empty box.
- <Bound t={line} /> renders bindLine(line, report) inside a span, or nothing when it returns null; a Line is a template string or { t, when } (skipped unless the path `when` holds something). useBind() returns (line) => string | null.
- Banner: when report.illustrative is true, every route (except /slides) shows a sticky full-width amber bar that cannot be dismissed, reading exactly: ILLUSTRATIVE DATA: layout preview, not results
- Footer on every route except /slides: the line "Data generated {generated_at}, schema {schema}." built with bind(), then the notes[] lines in muted text.
- index.html: <title>CaaP: Code as a Policy</title>, lang="en", an inline SVG favicon in the accent colour. Do not remove tags marked DO NOT REMOVE.

DO NOT BUILD: real page content, a theme toggle, i18n, a CMS, a state-management library, forms, a pricing table, a "trusted by" strip, a blog, a chat widget.

DONE WHEN: every route shows the nav, the amber banner and the data footer; /?data=missing shows the error panel; an unknown URL shows NotFound; the browser console is clean.

----- SPLIT -----

FILES. Create each file exactly as written. Do not rename, reformat or "improve" them.

FILE public/data/report.json
```json
{
  "schema": 1,
  "generated_at": "2026-12-02T14:05:00+01:00",
  "illustrative": true,
  "task": {
    "name": "pick_place_bowl",
    "text": "Pick up the cube and put it in the bowl."
  },
  "models": [
    {"key": "nemotron_super_vl_nebius", "id": "nvidia/Nemotron-3.5-Super-VL", "provider": "nebius", "open_weights": true, "role": "coder, judge, agent", "price_in": 0.30, "price_out": 0.90},
    {"key": "nemotron_lightning_nebius", "id": "nvidia/Nemotron-3_5-Lightning", "provider": "nebius", "open_weights": true, "role": "fast", "price_in": 0.06, "price_out": 0.24},
    {"key": "claude_sonnet", "id": "claude-sonnet-5-5", "provider": "anthropic", "open_weights": false, "role": "bench baseline", "price_in": 2.0, "price_out": 10.0}
  ],
  "synthesis": {
    "minutes": 11.7,
    "iterations": 5,
    "sim_runs": 5,
    "real_trials": 3,
    "llm_calls": 14,
    "tokens_in": 41200,
    "tokens_out": 6300,
    "usd": 0.018,
    "versions": [
      {"version": 1, "phase": "correctness", "sim_success": 6, "sim_total": 10, "median_time_s": 14.8, "refusals": {"too_fast@3": 2}, "changes": ["first draft from the seed skeleton"], "usd": 0.002},
      {"version": 2, "phase": "correctness", "sim_success": 9, "sim_total": 10, "median_time_s": 14.2, "refusals": {}, "changes": ["lowered the approach height to 6 cm", "merged retreat and home"], "usd": 0.003},
      {"version": 3, "phase": "real", "sim_success": 10, "sim_total": 10, "median_time_s": 13.9, "refusals": {}, "changes": ["corrected the x offset by 0.4 cm from the camera"], "real_success": 1, "real_total": 1, "usd": 0.004},
      {"version": 4, "phase": "speed", "sim_success": 10, "sim_total": 10, "median_time_s": 9.6, "refusals": {}, "changes": ["shorter durations"], "usd": 0.004},
      {"version": 5, "phase": "speed", "sim_success": 10, "sim_total": 10, "median_time_s": 7.9, "refusals": {}, "changes": ["opened the gripper during the final descent"], "real_success": 2, "real_total": 2, "usd": 0.005}
    ]
  },
  "policy": {
    "path": "runs/20261202-141502/policy_v5.py",
    "sim_success": 10,
    "sim_total": 10,
    "real_success": 9,
    "real_total": 10,
    "median_time_s": 7.9,
    "first_time_s": 14.2,
    "floor_s": 5.1,
    "llm_calls": 0,
    "usd_per_episode": 0.0
  },
  "agent": {
    "model_key": "nemotron_super_vl_nebius",
    "backend": "real",
    "episodes": 5,
    "successes": 3,
    "median_wall_s": 95.6,
    "median_llm_s": 87.2,
    "median_motion_s": 8.4,
    "calls_per_episode": 11,
    "tokens_in_per_episode": 52000,
    "tokens_out_per_episode": 3100,
    "usd_per_episode": 0.031,
    "rows": []
  },
  "compare": {
    "speedup": 12.1,
    "breakeven_episodes_time": 8,
    "breakeven_episodes_usd": 1,
    "cost_per_1000_agent": 31.0,
    "cost_per_1000_caap": 0.018,
    "projection": [
      {"label": "same token counts at Claude Sonnet 5.5 list price (projection)", "usd_per_episode": 0.14}
    ]
  },
  "bench": {
    "rows": [
      {"model_key": "nemotron_super_vl_nebius", "open_weights": true, "runs": 3, "passed": 3, "median_iters": 3, "median_minutes": 9.2, "usd_per_policy": 0.06, "median_latency_s": 14.1, "final_sim_success_median": 10, "final_cycle_s_median": 8.3, "reasoning": "low"},
      {"model_key": "claude_sonnet", "open_weights": false, "runs": 3, "passed": 3, "median_iters": 2, "median_minutes": 6.4, "usd_per_policy": 0.52, "median_latency_s": 9.8, "final_sim_success_median": 10, "final_cycle_s_median": 8.1}
    ],
    "seed_policy": {"success": 8, "total": 10, "cycle_s": 14.9},
    "protocol": {"seeds": 10, "max_iters": 8, "speed_iters": 3, "runs_per_model": 3}
  },
  "assets": {
    "run_dir": "runs/20261202-141502",
    "videos": {"policy_run": "media/policy_run.mp4", "agent_clip": "media/agent_clip.mp4"},
    "images": {},
    "terminal_svg": "runs/20261202-141502/terminal.svg",
    "events_jsonl": "runs/20261202-141502/events.jsonl"
  },
  "notes": ["ILLUSTRATIVE FIXTURE: these numbers are made up for layout work and are never shown as results."]
}
```

FILE src/types/report.ts
```ts
// src/types/report.ts
// Mirrors caap/report_schema.py (schema 1). The Python side only ADDS fields; it never renames or removes one.
// These types describe the NORMALISED shape: normalise() in src/lib/report.ts fills every key.
export interface ModelInfo {
  key: string; // registry key, e.g. "nemotron_super_vl_nebius"
  id: string; // provider model id, e.g. "nvidia/Nemotron-3.5-Super-VL"
  provider: string; // "nebius", "anthropic", ...
  open_weights: boolean; // false = closed model (benchmark baseline only)
  role: string; // "coder, judge, agent" ...
  price_in: number | null; // USD per 1M tokens
  price_out: number | null; // USD per 1M tokens
}
export interface VersionSummary {
  version: number;
  phase: string; // "correctness" | "real" | "speed"
  sim_success: number; // simulated rollouts passed ...
  sim_total: number; // ... out of this many
  median_time_s: number | null; // median seconds per successful episode
  refusals: Record<string, number>; // "<reason>@<step>" -> count, e.g. "too_fast@3": 2
  changes: string[]; // what the model changed in this version
  real_success: number | null; // real-arm trials passed (null = none run)
  real_total: number | null;
  accepted: boolean;
  usd: number; // LLM spend for this version
}
export interface Synthesis {
  // what it cost to produce the policy (one time)
  minutes: number;
  iterations: number;
  sim_runs: number;
  real_trials: number;
  llm_calls: number;
  tokens_in: number;
  tokens_out: number;
  usd: number;
  versions: VersionSummary[];
}
export interface PolicySummary {
  // the final frozen policy
  path: string;
  sim_success: number;
  sim_total: number;
  real_success: number;
  real_total: number;
  median_time_s: number | null; // per successful episode, motion only
  first_time_s: number | null; // the first correct version's time
  floor_s: number | null; // physical floor at vmax
  llm_calls: number; // at run time: always 0
  usd_per_episode: number;
}
export interface AgentSummary {
  // the live LLM agent baseline (same model, same Skills, same safety layer)
  model_key: string;
  backend: string; // "sim" | "real"
  episodes: number;
  successes: number;
  median_wall_s: number | null;
  median_llm_s: number | null;
  median_motion_s: number | null;
  calls_per_episode: number | null;
  tokens_in_per_episode: number | null;
  tokens_out_per_episode: number | null;
  usd_per_episode: number | null;
  rows: Array<Record<string, unknown>>; // EpisodeRecord dicts: success, wall_s, llm_s, motion_s, llm_calls, usd, ...
}
export interface Comparison {
  speedup: number | null; // agent median wall / policy median wall
  breakeven_episodes_time: number | null;
  breakeven_episodes_usd: number | null;
  cost_per_1000_agent: number | null;
  cost_per_1000_caap: number | null; // synthesis only
  projection: Array<{ label?: string; usd_per_episode?: number; [k: string]: unknown }>; // always show as a labelled PROJECTION
}
export interface BenchRow {
  model_key: string;
  open_weights: boolean;
  runs: number;
  passed: number;
  median_iters: number | null;
  median_minutes: number | null;
  usd_per_policy: number | null;
  median_latency_s: number | null;
  final_sim_success_median: number | null;
  final_cycle_s_median: number | null;
  reasoning: string | null;
  notes: string;
}
export interface Bench {
  rows: BenchRow[];
  seed_policy: { success: number; total: number; cycle_s: number | null } | null; // the no-model row
  protocol: Record<string, unknown>; // seeds, iterations, prompt hash, commit
}
export interface SupervisorSummary {
  // takeovers after the frozen policy could not finish an episode (the policy's own numbers never include a rescue)
  model_key: string; // "" when the supervisor is not a model from the registry
  backend: string; // "sim" | "real"
  episodes: number; // policy episodes on that backend
  policy_success: number; // ... finished by the policy ALONE
  takeovers: number; // ... continued by the supervisor
  rescued: number; // takeovers after which the environment says the task is done
  median_s: number | null; // wall time of one takeover
  usd_per_takeover: number | null;
  usd_per_episode: number | null; // spread over every episode
  calls_per_takeover: number | null;
  triggers: Record<string, number>; // "failed" | "error" | "stuck" | "wrong_result" -> count
  rows: Array<Record<string, unknown>>; // placement, version, trigger, reason, diagnosis, ok, turns, wall_s, usd, stopped_by
}
export interface Assets {
  run_dir: string;
  videos: Record<string, string>; // name -> relative path
  images: Record<string, string>;
  terminal_svg: string | null;
  events_jsonl: string | null;
}
export interface ReportData {
  schema: number;
  generated_at: string;
  illustrative: boolean; // true only for fixtures: the site shows a banner
  task: { name?: string; text?: string; [k: string]: unknown };
  models: ModelInfo[];
  synthesis: Synthesis;
  policy: PolicySummary;
  agent: AgentSummary | null;
  compare: Comparison | null;
  bench: Bench | null;
  supervisor?: SupervisorSummary | null; // null, or absent in an older report.json: no episode was taken over
  assets: Assets;
  notes: string[];
}
```

FILE src/content/facts.ts
```ts
// src/content/facts.ts
// The ONLY place where numbers that are not in report.json may live: external facts, each with its source.
// Copy refers to them as {fact.<id>.<field>}, for example {fact.ifr.value}.
export const FACTS = {
  ifr: {
    value: "603,307",
    label: "industrial robots installed worldwide in 2025",
    source: "IFR, World Robotics 2026",
    url: "https://ifr.org/img/worldrobotics/Executive_Summary_WR_2026_-_Industrial_Robots.pdf",
  },
  shah: {
    value: "four to five times",
    label: "what integration generally costs compared with the robot itself",
    source: "Julie Shah, MIT Sloan, 2021 (second-hand figure, no study named)",
    url: "https://mitsloan.mit.edu/ideas-made-to-matter/how-smaller-firms-can-harness-potential-collaborative-robots",
  },
  amp1: {
    value: "211 of 280 s",
    reasoning: "211",
    total: "280",
    label: "spent reasoning per successful real-world episode (mean over successful trials)",
    source: "Apple AMP1, arXiv 2611.09892, Table 1",
    url: "https://arxiv.org/abs/2611.09892",
  },
} as const;

export const LINKS = {
  repo: "https://github.com/rokbenko/caap",
  pokeWiggle: "https://pokeandwiggle.com/blog/agentic-robotics",
  amp1Paper: "https://arxiv.org/abs/2611.09892",
} as const;
```

FILE src/lib/bind.ts
```ts
// src/lib/bind.ts
import { FACTS } from "@/content/facts";
import type { ReportData } from "@/types/report";

const trim = (n: number, digits: number) => String(Number(n.toFixed(digits)));

/** Format one value. Returns null when it is missing, so the caller can hide the line (never show 0 for "unknown"). */
export function fmt(value: unknown, filter?: string): string | null {
  if (value === null || value === undefined) return null;
  if (filter === "refusals") {
    if (typeof value !== "object" || Array.isArray(value)) return null;
    const parts = Object.entries(value as Record<string, number>).map(([key, count]) => {
      const [reason, step] = key.split("@");
      return `${reason}${step ? ` at step ${step}` : ""}${count > 1 ? ` x${count}` : ""}`;
    });
    return parts.length ? parts.join(", ") : null;
  }
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "string") return value === "" ? null : value;
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  switch (filter) {
    case "usd":
      return new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 4 }).format(value);
    case "k":
      return Math.abs(value) >= 1000 ? `${trim(value / 1000, 1)}k` : trim(value, 0);
    case "int":
      return new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 }).format(value);
    case "x":
      return `${trim(value, 1)}x`;
    case "s":
      return `${trim(value, 2)} s`;
    case "min":
      return `${trim(value, 1)} min`;
    default:
      return trim(value, 2);
  }
}

/** Resolve "a.b[0].c", "a[-1]" (last element) and "a[key=value]" (first element whose key equals value). */
export function lookup(root: unknown, path: string): unknown {
  let cur: any = root;
  for (const m of path.matchAll(/([^.[\]]+)|\[([^\]]+)\]/g)) {
    if (cur === null || cur === undefined) return undefined;
    if (m[1] !== undefined) {
      cur = cur[m[1]];
      continue;
    }
    if (!Array.isArray(cur)) return undefined;
    const sel = m[2];
    const eq = sel.indexOf("=");
    if (eq > 0) {
      const k = sel.slice(0, eq), v = sel.slice(eq + 1);
      cur = cur.find((el) => el != null && String(el[k]) === v);
    } else {
      const i = Number(sel);
      cur = Number.isInteger(i) ? cur[i < 0 ? cur.length + i : i] : undefined;
    }
  }
  return cur;
}

// {path} or {path|filter} or {path|pos|filter}; "pos" means: missing unless the number is greater than 0.
const TOKEN = /\{([A-Za-z0-9_.[\]=-]+)((?:\|[a-z]+)*)\}/g;

/**
 * Fill tokens from the report (and {fact.<id>.<field>} from src/content/facts.ts).
 * Returns null if ANY token is missing, so a sentence with an unknown number disappears instead of showing 0.
 */
export function bind(template: string, report: ReportData): string | null {
  const root = { ...report, fact: FACTS };
  let missing = false;
  const out = template.replace(TOKEN, (_all, path: string, chain: string) => {
    const filters = chain.split("|").filter(Boolean);
    const value = lookup(root, path);
    const ok = !filters.includes("pos") || (typeof value === "number" && value > 0);
    const text = ok ? fmt(value, filters.find((f) => f !== "pos")) : null;
    if (text === null) {
      missing = true;
      return "";
    }
    return text;
  });
  return missing ? null : out;
}

/** A copy line: a template, or { t, when } which is skipped unless the path `when` holds something worth showing. */
export type Line = string | { t: string; when: string };

/** True when the path holds something to show: a number above 0, a non-empty string, array or object, or true. */
export function has(report: ReportData, path: string): boolean {
  const v = lookup({ ...report, fact: FACTS }, path);
  if (typeof v === "number") return v > 0;
  if (typeof v === "string") return v !== "";
  if (Array.isArray(v)) return v.length > 0;
  if (v !== null && typeof v === "object") return Object.keys(v).length > 0;
  return v === true;
}

/** bind() for a Line: null when a token is missing or when `when` is not present. */
export function bindLine(line: Line, report: ReportData): string | null {
  if (typeof line === "string") return bind(line, report);
  return has(report, line.when) ? bind(line.t, report) : null;
}
```

FILE src/lib/report.ts
```ts
// src/lib/report.ts
import type { ReportData } from "@/types/report";

const num = (v: unknown, d = 0): number => (typeof v === "number" && Number.isFinite(v) ? v : d);
const nul = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
const str = (v: unknown, d = ""): string => (typeof v === "string" ? v : d);
const obj = (v: unknown): Record<string, any> =>
  v !== null && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, any>) : {};
const arr = (v: unknown): any[] => (Array.isArray(v) ? v : []);
const optional = (v: unknown): Record<string, any> | null => (v === null || v === undefined ? null : obj(v));

/** Tolerant like the Python loader: unknown keys are kept, missing keys get defaults, null sections stay null. */
export function normalise(raw: unknown): ReportData {
  const r = obj(raw), s = obj(r.synthesis), p = obj(r.policy), as = obj(r.assets);
  const a = optional(r.agent), c = optional(r.compare), b = optional(r.bench), u = optional(r.supervisor);
  return {
    ...r,
    schema: num(r.schema, 1),
    generated_at: str(r.generated_at),
    illustrative: r.illustrative === true,
    task: obj(r.task),
    models: arr(r.models).map((m) => ({
      ...obj(m), key: str(obj(m).key), id: str(obj(m).id), provider: str(obj(m).provider),
      open_weights: obj(m).open_weights === true, role: str(obj(m).role),
      price_in: nul(obj(m).price_in), price_out: nul(obj(m).price_out),
    })),
    synthesis: {
      ...s,
      minutes: num(s.minutes), iterations: num(s.iterations), sim_runs: num(s.sim_runs),
      real_trials: num(s.real_trials), llm_calls: num(s.llm_calls),
      tokens_in: num(s.tokens_in), tokens_out: num(s.tokens_out), usd: num(s.usd),
      versions: arr(s.versions).map((x) => {
        const v = obj(x);
        return {
          ...v, version: num(v.version), phase: str(v.phase),
          sim_success: num(v.sim_success), sim_total: num(v.sim_total), median_time_s: nul(v.median_time_s),
          refusals: obj(v.refusals), changes: arr(v.changes).map(String),
          real_success: nul(v.real_success), real_total: nul(v.real_total),
          accepted: v.accepted !== false, usd: num(v.usd),
        };
      }),
    },
    policy: {
      ...p, path: str(p.path),
      sim_success: num(p.sim_success), sim_total: num(p.sim_total),
      real_success: num(p.real_success), real_total: num(p.real_total),
      median_time_s: nul(p.median_time_s), first_time_s: nul(p.first_time_s), floor_s: nul(p.floor_s),
      llm_calls: num(p.llm_calls), usd_per_episode: num(p.usd_per_episode),
    },
    agent: a && {
      ...a, model_key: str(a.model_key), backend: str(a.backend, "sim"),
      episodes: num(a.episodes), successes: num(a.successes),
      median_wall_s: nul(a.median_wall_s), median_llm_s: nul(a.median_llm_s), median_motion_s: nul(a.median_motion_s),
      calls_per_episode: nul(a.calls_per_episode), tokens_in_per_episode: nul(a.tokens_in_per_episode),
      tokens_out_per_episode: nul(a.tokens_out_per_episode), usd_per_episode: nul(a.usd_per_episode),
      rows: arr(a.rows).map(obj),
    },
    compare: c && {
      ...c, speedup: nul(c.speedup),
      breakeven_episodes_time: nul(c.breakeven_episodes_time), breakeven_episodes_usd: nul(c.breakeven_episodes_usd),
      cost_per_1000_agent: nul(c.cost_per_1000_agent), cost_per_1000_caap: nul(c.cost_per_1000_caap),
      projection: arr(c.projection).map(obj),
    },
    bench: b && {
      ...b,
      rows: arr(b.rows).map((x) => {
        const w = obj(x);
        return {
          ...w, model_key: str(w.model_key), open_weights: w.open_weights === true,
          runs: num(w.runs), passed: num(w.passed), median_iters: nul(w.median_iters),
          median_minutes: nul(w.median_minutes), usd_per_policy: nul(w.usd_per_policy),
          median_latency_s: nul(w.median_latency_s), final_sim_success_median: nul(w.final_sim_success_median),
          final_cycle_s_median: nul(w.final_cycle_s_median),
          reasoning: typeof w.reasoning === "string" ? w.reasoning : null, notes: str(w.notes),
        };
      }),
      seed_policy: b.seed_policy == null ? null : {
        ...obj(b.seed_policy), success: num(obj(b.seed_policy).success),
        total: num(obj(b.seed_policy).total), cycle_s: nul(obj(b.seed_policy).cycle_s),
      },
      protocol: obj(b.protocol),
    },
    supervisor: u && {
      ...u, model_key: str(u.model_key), backend: str(u.backend, "sim"),
      episodes: num(u.episodes), policy_success: num(u.policy_success),
      takeovers: num(u.takeovers), rescued: num(u.rescued),
      median_s: nul(u.median_s), calls_per_takeover: nul(u.calls_per_takeover),
      usd_per_takeover: nul(u.usd_per_takeover), usd_per_episode: nul(u.usd_per_episode),
      triggers: obj(u.triggers), rows: arr(u.rows).map(obj),
    },
    assets: {
      ...as, run_dir: str(as.run_dir), videos: obj(as.videos), images: obj(as.images),
      terminal_svg: typeof as.terminal_svg === "string" ? as.terminal_svg : null,
      events_jsonl: typeof as.events_jsonl === "string" ? as.events_jsonl : null,
    },
    notes: arr(r.notes).map(String),
  };
}

// ?data=<name> loads /data/report.<name>.json instead (QA only). Read once, at start.
const DATA_NAME = new URLSearchParams(window.location.search).get("data");

export async function loadReport(): Promise<ReportData> {
  const url = DATA_NAME && /^[A-Za-z0-9_-]+$/.test(DATA_NAME) ? `/data/report.${DATA_NAME}.json` : "/data/report.json";
  const res = await fetch(`${url}?t=${Date.now()}`, { cache: "no-store" });
  const type = res.headers.get("content-type") ?? "";
  if (!res.ok || type.includes("text/html")) throw new Error(`${url} is missing (HTTP ${res.status})`);
  let raw: unknown;
  try {
    raw = await res.json();
  } catch {
    throw new Error(`${url} is not valid JSON`);
  }
  return normalise(raw);
}
```

FILE src/lib/availability.ts
```ts
// src/lib/availability.ts
import type { ReportData } from "@/types/report";

// A section renders only when its helper is true. Otherwise it disappears completely (no heading, no zeros).
export const hasPolicy = (r: ReportData) => r.policy.sim_total > 0;
export const hasSynthesis = (r: ReportData) => r.synthesis.versions.length > 0;
export const hasAgent = (r: ReportData) => r.agent !== null && r.agent.episodes > 0;
export const hasCompare = (r: ReportData) => r.compare !== null;
export const hasBench = (r: ReportData) => r.bench !== null && r.bench.rows.length > 0; // table B: coders compared
export const hasSeed = (r: ReportData) => r.bench !== null && r.bench.seed_policy !== null; // the no-model row
export const hasSupervisor = (r: ReportData) => (r.supervisor?.takeovers ?? 0) > 0; // an episode was taken over
```
````

**Check after build (A).** Dark page with the top nav; the amber bar "ILLUSTRATIVE DATA: layout preview, not results" on `/`, `/run`, `/results`; a footer reading "Data generated 2026-12-02T14:05:00+01:00, schema 1." and the note "ILLUSTRATIVE FIXTURE: ..."; `/slides` shows a plain page with no nav; `/?data=missing` shows the error panel with a Retry button; `/nothing` shows NotFound. If the browser console shows errors, paste fix-it **F3**.

---

## Instructions: paste into Project settings, then Instructions

This is not a chat message. After Block A has built, open **Project settings**, then **Instructions**, and paste the text below (Lovable's documentation says instructions are always included in context and allows up to 10,000 characters; this text is much shorter). It keeps later edits honest, including edits you ask for months from now.

````text
You maintain CaaP, a static React site (Vite, TypeScript, Tailwind, shadcn/ui, React Router) that presents a robot-arm research project. Routes: / (product page), /run (replay viewer), /results (comparison tables), /slides (7-slide pitch deck).

Non-negotiable rules:
1. Frontend only. No backend, Supabase, auth, login, database, analytics, tracking, cookie banner or external API. No CDN scripts or web-font links; fonts are bundled. Dark theme only, one accent colour #76B900.
2. Never hard-code a result number. Every number comes from /data/report.json (fetched at runtime with the cache disabled) through bind(), bindLine() and fmt() in src/lib/bind.ts. External facts (IFR, Shah, AMP1) live only in src/content/facts.ts. Differences and ratios are computed in code from report fields. Digits inside proper names (SO-101, Nemotron 3.5, RoboLab-120, AMP1), dates, units (per 1M tokens, per 1,000 episodes) and CSS are fine.
3. If a section's data is null, empty or missing, hide the whole section, heading included. Never show 0, "undefined", "NaN" or an empty box for missing data; table cells show "n/a".
4. Copy lives in src/content/site.ts and src/content/slides.ts. Change copy only there and only when asked.
5. When report.illustrative is true, every route shows the banner "ILLUSTRATIVE DATA: layout preview, not results".
6. Honesty. The customer (automation integrators serving small and medium manufacturers) and any willingness to pay are always labelled "Hypothesis, not validated". Closed models (Claude, GPT) are benchmark baselines only, and only mentioned when the data holds one. Never mention a coder comparison or a rescue the data does not contain, and never count a supervisor's rescue as the policy's success. Apple's AMP1 and Poke & Wiggle are credited as inspiration; no Apple code is included. RoboLab-120 appears only as a roadmap line. No stock photos, fake logos, testimonials, customer names or invented numbers. If the data shows a baseline winning a row, show it.
7. Videos are plain <video muted controls playsInline preload="metadata" poster> elements loading /media/policy_run.mp4 and /media/agent_clip.mp4 with posters /media/<name>.jpg. Show a neat placeholder when a file is missing. Never autoplay.
8. The site must work in a private window: no required localStorage, sessionStorage or cookies.
9. Do not ask clarifying questions. Follow the prompt, make the smallest change that satisfies it, and list assumptions at the end of your reply. Do not add features, pages or dependencies that were not requested. Do not remove tags in index.html marked DO NOT REMOVE.
````

---

## Block B: product page `/`, replay viewer `/run`, results `/results`

````text
Continue the CaaP site. Step A exists (data layer with bind(), bindLine(), has(), fmt(), lookup() and useReport(), design system, banner, FACTS and LINKS). This step builds the content pages /, /run and /results. Do not touch the data layer or the design tokens. Do not ask questions; list your assumptions at the end.

RULES
1. All copy comes from src/content/site.ts (FILES section) and is rendered through bindLine(). A string that returns null is not rendered; a section whose availability helper is false hides completely, heading included. Never type a number into JSX. Differences and ratios may be computed from report fields; external facts come only from FACTS.
2. Honesty. Show the chip "Hypothesis, not validated" wherever hyp is true, the badge SITE.models.badges.closed on every model with open_weights false, and an amber chip "PROJECTION, NOT MEASURED" on every compare.projection row. Never claim an advantage the data does not show: if compare.speedup is below 1 use labelBelowOne and a neutral colour. In tables mark the better value of each comparable row (accent colour, bold, a small "better" tag) whichever column wins. Never mention a comparison or a closed model the data does not hold.
3. Charts are plain SVG or CSS: horizontal bars on one baseline, name left, value at the bar end, 12px thick, 4px rounded ends; policy and open models in accent #76B900, the rest neutral grey; never colour alone; no pies or dual axes. Each chart sits beside its table.

PAGE /  (sections in this order, each a <Section>)
1 Hero (SITE.hero), left-aligned with generous padding: eyebrow, h1, lead lines (at most 65 characters wide), a primary button to /run, a secondary to /results, then the "powered" line.
2 Proof (SITE.proof): label, source line, four Stat tiles in a row (stacked on phones), values 64px or larger, details in muted text. Needs hasPolicy; the first tile also needs hasCompare.
3 Problem (SITE.problem): the points as labelled rows (chip where hyp is true) and three fact tiles from FACTS (value in accent mono at 56px or more, label, source as an external link).
4 How it works (SITE.how): the task line, then five numbered steps in a row (a column on phones).
5 Watch it run (SITE.watch): two VideoPlayers side by side (agent_clip left, policy_run right) with titles and captions; if one clip is missing the other takes the full width.
6 Models (SITE.models): intro lines, then a card per models[] entry: id in mono, provider, open or closed badge, role words explained by roleGlossary, the price line from price_in, price_out and priceSuffix via fmt() (hidden when null); then closedNote and the usage line.
7 Responsible (SITE.responsible): six cards.
8 Company (SITE.company): the lines with their chips, the "Next" roadmap, the credits, then SITE.footer.built.

PAGE /run  (needs hasSynthesis, else a calm "No run recorded yet" panel)
Title, intro, chips (SITE.run.chips), a Sparkline of median_time_s per version with floor_s as a thin labelled reference line. Then <IterationCards />, one Card per synthesis.versions[]: "v{version}", a phase chip with its gloss from SITE.run.phases, a SimBar of sim_success out of sim_total (segments up to 20, else continuous), median_time_s, refusals as chips via fmt(value, "refusals"), a "Refusal repaired" tag when a refusal key of the previous version is absent here, the changes list, real_success/real_total when real_total is not null, usd, and "Not accepted" when accepted is false. Prop compact renders one line per version (v, bar, time, refusal chip). Export useReplay(count) returning { index, playing, play, pause, next, reset }. Buttons Play replay, Pause, Next version, Show all: Play reveals the cards one by one every 1.2 s with the current card in an accent border; initially all cards show; no animation under prefers-reduced-motion. Below: the ladder and files lines in mono.

PAGE /results  (each block hides alone)
Table A (needs hasAgent; SITE.results.a): sub and protocol lines, then a DataTable with the three headers; each cell is its array (one line per entry, null entries skipped, an empty cell "n/a"); where a row has a compare pair of paths and a better direction, read both with lookup() and mark the better value. Above it a Stat with speedLabel and compare.speedup (needs hasCompare). Beside it SpeedBars: agent median_wall_s against policy median_time_s, floor_s marked when present. Below: compare.projection rows (chip, label, usd_per_episode per episode) and a collapsed <details> with agent.rows as a table (the SITE.results.raw.columns that exist).
Supervisor card (needs hasSupervisor): SITE.results.supervisor, directly under table A, the title and one row per line.
No-model card (needs hasSeed, shown only when there is no table B): SITE.results.seedCard, under table A.
Table B (needs hasBench; SITE.results.b): title, sub, closedNote, then one column per SITE.results.b.columns; Model shows the id from models[] by key (else the key), Weights an Open or Closed badge, Passed passed/runs; null cells show "n/a". When hasSeed the last row is the no-model row from bench.seed_policy (label noModel; success/total, cycle_s). Beside it a bar chart of usd_per_policy per model. Under it every key and value of bench.protocol as small mono chips.
Export CompareTableA, BenchTableB, SpeedBars, IterationCards, FactTiles (prop ids), ModelCards, SeedCard and SupervisorCard, each with a compact prop (fewer columns, larger type), for the slides.

VIDEOPLAYER: props name, title, captions, onMissing: <video controls muted playsInline preload="metadata" poster="/media/{name}.jpg"> with <source src="/media/{name}.mp4" type="video/mp4">. On an error of the video or source show a 16:9 placeholder (SITE.watch.missing, path in mono) and call onMissing.

DO NOT BUILD: login, pricing numbers, testimonials, logos, a chart library, or any number not from report.json or FACTS.

DONE WHEN: with the fixture, / leads with the problem and shows proof tiles, sourced facts, steps, video placeholders, model cards (two open, one closed) and guardrail cards; /run shows five cards and Play works; /results shows tables A and B, the no-model row and the bars; ?data=nulls removes the agent, comparison and coder-comparison parts with no zeros and no word about closed models; ?data=seedonly keeps only the no-model card. The supervisor card shows only when the data holds a takeover (?data=supervisor), so not with the fixture.

----- SPLIT -----

FILES. Create exactly this file.

FILE src/content/site.ts
```ts
// src/content/site.ts
// All copy for /, /run and /results. Every string is a template: {path|filter} tokens are filled from
// report.json by bind(); a string with a missing value is NOT rendered (never shown with a zero).
// A { t, when } line is also skipped unless the path in `when` holds something. Change copy here, not in components.
import type { Line } from "@/lib/bind";

export const SITE = {
  meta: {
    title: "CaaP: Code as a Policy",
    description: "An LLM writes, tests and revises one Python policy for a robot arm. The final policy runs with no LLM at all.",
  },
  nav: [
    { label: "Product", to: "/" },
    { label: "Replay", to: "/run" },
    { label: "Results", to: "/results" },
    { label: "Slides", to: "/slides" },
  ],
  hero: {
    eyebrow: "Code as a Policy",
    title: "The robot is the cheap part.",
    lead: [
      "Integration generally costs {fact.shah.value} the robot itself (MIT's Julie Shah, 2021; a second-hand figure, no study named).",
      "CaaP lets an open LLM write the robot's program once, test it in simulation and on the real arm, and hand you plain Python.",
      "The final policy runs with {policy.llm_calls} LLM calls.",
    ],
    primary: "Replay the run",
    secondary: "See the numbers",
    powered: "Powered by NVIDIA Nemotron on Nebius Token Factory.",
  },
  proof: {
    label: "Measured, not claimed",
    source: "Read from report.json, generated {generated_at}.",
    stats: [
      {
        value: "{compare.speedup|x}",
        label: "faster per successful episode than the live LLM agent",
        labelBelowOne: "the live LLM agent is faster per successful episode",
        details: ["{agent.median_wall_s|s} for the agent, {policy.median_time_s|s} for the frozen policy."],
      },
      {
        value: "{policy.median_time_s|s}",
        label: "per successful episode, frozen policy, motion only",
        details: ["First correct version: {policy.first_time_s|s}.", "Physical floor at maximum speed: {policy.floor_s|s}."],
      },
      {
        value: "{policy.llm_calls}",
        label: "LLM calls at run time, by the policy",
        details: ["{synthesis.llm_calls|pos} LLM calls once, to write the policy."],
      },
      {
        value: "{policy.sim_success}/{policy.sim_total|pos}",
        label: "simulated rollouts passed",
        details: ["{policy.real_success}/{policy.real_total|pos} on the real arm."],
      },
    ],
  },
  problem: {
    label: "The problem",
    title: "Every robot cell needs a program, and someone has to write it.",
    points: [
      { k: "Who", t: "An automation integrator that builds robot cells for small and medium manufacturers.", hyp: true },
      { k: "How often", t: "Every new part, variant or layout needs its own program, so the work repeats for every cell. This is a framing, not survey data.", hyp: true },
      { k: "What they do today", t: "They hand-program the cell, with teach pendants or scripts. MIT Sloan notes it can be very difficult for small and medium firms to take this work in-house." },
      { k: "The new workaround", t: "An LLM agent that steers the arm live. It makes the arm wait: Apple's AMP1 spent {fact.amp1.reasoning} of its {fact.amp1.total} s per successful real-world episode reasoning." },
      { k: "Would they pay?", t: "Unknown. Willingness to pay is a hypothesis that has not been tested.", hyp: true },
    ],
    facts: ["ifr", "shah", "amp1"],
  },
  how: {
    label: "How it works",
    title: "One sentence in. One reviewable policy out.",
    task: "Task: {task.text}",
    steps: [
      { title: "Write", body: ["An open LLM writes one Python policy over a small, safe skill API for an SO-101 arm."] },
      { title: "Check", body: ["A static allow-list check, then simulated rollouts in MuJoCo.", "Final policy: {policy.sim_success}/{policy.sim_total|pos} passed."] },
      { title: "Test for real", body: ["A trial on the arm with camera feedback; the LLM revises the code.", "{synthesis.real_trials|pos} real trials in this run."] },
      { title: "Speed up", body: ["Shorter durations and merged waypoints, each candidate re-validated in simulation.", "{policy.first_time_s|s} for the first correct version, {policy.median_time_s|s} for the final policy."] },
      { title: "Run forever", body: ["The final policy runs with no LLM in the loop.", "It makes {policy.llm_calls} LLM calls per episode.", "If it ever gets stuck, a supervisor model can take over the same episode."] },
    ],
  },
  watch: {
    label: "Watch it run",
    missing: "Recorded clip not available yet.",
    policy: {
      title: "Frozen CaaP policy",
      captions: ["The final policy on the SO-101.", "{policy.llm_calls} LLM calls at run time.", "{policy.median_time_s|s} per successful episode (median)."],
    },
    agent: {
      title: "Live LLM agent (same model)",
      captions: ["The same model steering the arm turn by turn, with a camera image every turn.", "{agent.median_wall_s|s} per successful episode (median), {agent.median_llm_s|s} of it waiting for the LLM."],
    },
  },
  models: {
    label: "Models",
    title: "Open weights on Nebius Token Factory",
    intro: [
      { t: "Nemotron 3.5 Super VL reads images and writes code, so one open model is the coder, the vision judge, the default supervisor and the controller of the live-agent baseline.", when: "models[key=nemotron_super_vl_nebius].key" },
      { t: "Nemotron 3.5 Lightning is the fast, text-only role.", when: "models[key=nemotron_lightning_nebius].key" },
      "Disclosure: Claude Code was the developer tool that wrote the repository. This page and the slides were generated with Lovable, an AI app builder.",
    ] as Line[],
    closedNote: { t: "Closed models are benchmark baselines only: they appear in the coder comparison and never in the product path.", when: "models[open_weights=false].key" } as Line,
    usage: "Token Factory use for the whole synthesis: {synthesis.llm_calls|pos} calls, {synthesis.tokens_in|k} tokens in, {synthesis.tokens_out|k} out, {synthesis.usd|usd}.",
    priceSuffix: "per 1M tokens",
    badges: { open: "Open weights", closed: "Closed: benchmark baseline only" },
    roleGlossary: {
      coder: "writes and revises the policy code",
      judge: "reads before and after camera images and returns a verdict",
      agent: "steers the arm live in the baseline",
      supervisor: "finishes an episode the policy could not finish",
      fast: "fast, low-cost, text-only role",
      bench: "open coder in the coder comparison",
      "bench baseline": "closed baseline in the coder comparison only",
    } as Record<string, string>,
  },
  responsible: {
    label: "Responsible design",
    title: "Guardrails at every step",
    items: [
      { title: "Sandboxed code", body: "Generated code runs only inside an AST allow-list sandbox, in a separate process with a timeout." },
      { title: "Refusals before motion", body: "Every motion is validated and refused with a reason before it reaches the arm." },
      { title: "Simulation gate", body: "A policy must clear the simulation gate before it may touch the robot. Supervisor code has not been through that gate, so on the arm it moves at half speed at most." },
      { title: "Humans in the loop", body: "A keyboard e-stop, a tracking-error watchdog and a human reset key on every real trial. On the arm, a supervisor continues only after a person presses a key, and never after an e-stop." },
      { title: "No LLM in the policy", body: "The final policy is fixed code that makes {policy.llm_calls} LLM calls, so it is easy to audit. A supervisor model is called only when the policy could not finish." },
      { title: "Honest baselines", body: "Baselines use the same model, API and safety layer. Failures are reported and closed-model use is disclosed." },
    ],
  },
  company: {
    label: "Who it is for",
    title: "Why this could be a company",
    hypothesisChip: "Hypothesis, not validated",
    lines: [
      { t: "Customer: automation integrators serving small and medium manufacturers.", hyp: true },
      { t: "Pricing idea: a per-cell licence or usage-based synthesis. Willingness to pay has not been tested.", hyp: true },
      { t: "Why it could be a company: every cell an integrator ships is a program someone must write and maintain. CaaP makes the first working version fast and leaves auditable code." },
      { t: "In this run, the whole synthesis from first draft to final policy took {synthesis.minutes|pos|min} and {synthesis.usd|usd} of LLM spend." },
    ],
    roadmapTitle: "Next",
    roadmap: [
      "Evaluate on RoboLab-120 with a held-out-seed protocol. The public leaderboard currently pauses submissions.",
      "More tasks (a new task is a new YAML file) and more LeRobot arms.",
    ],
  },
  credits: {
    title: "Credits and provenance",
    items: [
      "Design ideas from Apple's AMP1 (On Agentic Manipulation Policies, arXiv 2611.09892): timed min-jerk waypoints with refusals, images to the coder, a recovery skill, a notes file, reasoning effort as a dial. No Apple code is included.",
      "Poke & Wiggle's agentic robotics skills harness, Code as Policies and CaP-X for the code-as-policy framing.",
      "LeRobot (Apache-2.0) drives the SO-101. The author's own quackd LeRobot adapter (rest pose and torque handling) is a dependency that predates the hackathon. MuJoCo Menagerie robotstudio_so101 (Apache-2.0) is the simulated arm.",
      "Built with Claude Code as the developer tool. This page and the slides were generated with Lovable.",
    ],
    source: "Source code: github.com/rokbenko/caap (Apache-2.0).",
  },
  footer: {
    data: "Data generated {generated_at}, schema {schema}.",
    built: "Built live at Accel AI Innovate Berlin, 2 Dec 2026.",
  },
  run: {
    title: "Replay: how the policy was written",
    intro: [
      "Each card is one version the model wrote.",
      "The bar shows how many simulated rollouts it passed. A refusal is a motion the safety layer rejected before it reached the arm. The list shows what the model changed.",
    ],
    phases: {
      correctness: "Make it pass in simulation",
      real: "Adapt it to the real arm with camera feedback",
      speed: "Shorten the motion while it stays valid",
    } as Record<string, string>,
    chips: [
      "{synthesis.iterations|pos} iterations",
      "{synthesis.sim_runs|pos} simulation runs",
      "{synthesis.real_trials|pos} real trials",
      "{synthesis.llm_calls|pos} LLM calls",
      "{synthesis.tokens_in|k} tokens in, {synthesis.tokens_out|k} out",
      "{synthesis.minutes|pos|min}",
      "{synthesis.usd|usd}",
    ],
    ladder: ["First correct version: {policy.first_time_s|s}.", "Final policy: {policy.median_time_s|s}.", "Physical floor at maximum speed: {policy.floor_s|s}."],
    files: ["Policy file: {policy.path}", "Run folder: {assets.run_dir}"],
    buttons: { play: "Play replay", pause: "Pause", next: "Next version", reset: "Show all" },
    repaired: "Refusal repaired",
    notAccepted: "Not accepted",
  },
  results: {
    title: "Results",
    intro: ["Every number on this page is read from report.json.", "If a baseline beats the policy on a row, the table shows it."],
    a: {
      title: "A. Live LLM agent vs frozen policy",
      sub: "Same model, same Skills API, same safety layer and speed scale. The agent sees a camera image every turn; the policy is fixed code.",
      protocol: [
        "The agent gets up to {agent.rows[0].notes.max_turns|pos} turns or {agent.rows[0].notes.wall_cap_s|pos} s per episode.",
        "The environment ends the episode when the cube is in the bowl, never the model.",
      ],
      headers: ["", "Live LLM agent", "Frozen CaaP policy"],
      rows: [
        { label: "Successes", agent: ["{agent.successes}/{agent.episodes|pos} on {agent.backend}"], policy: ["sim {policy.sim_success}/{policy.sim_total|pos}", "real {policy.real_success}/{policy.real_total|pos}"] },
        { label: "Seconds per successful episode (median)", agent: ["{agent.median_wall_s|s}"], policy: ["{policy.median_time_s|s}, motion only"], compare: ["agent.median_wall_s", "policy.median_time_s"], better: "lower" },
        { label: "Where the time goes", agent: ["{agent.median_llm_s|s} waiting for the LLM", "{agent.median_motion_s|s} moving"], policy: ["{policy.llm_calls} LLM calls", "{policy.median_time_s|s} moving"] },
        { label: "LLM calls per episode", agent: ["{agent.calls_per_episode}"], policy: ["{policy.llm_calls}"], compare: ["agent.calls_per_episode", "policy.llm_calls"], better: "lower" },
        { label: "Tokens per episode (in / out)", agent: ["{agent.tokens_in_per_episode|k} / {agent.tokens_out_per_episode|k}"], policy: ["none ({policy.llm_calls} LLM calls)"] },
        { label: "USD per episode", agent: ["{agent.usd_per_episode|usd}"], policy: ["{policy.usd_per_episode|usd}"], compare: ["agent.usd_per_episode", "policy.usd_per_episode"], better: "lower" },
        { label: "One-time synthesis", agent: ["not applicable"], policy: ["{synthesis.minutes|pos|min}", "{synthesis.iterations|pos} iterations", "{synthesis.usd|usd}"] },
        { label: "Break-even", agent: ["not applicable"], policy: ["{compare.breakeven_episodes_time|pos} episodes on time", "{compare.breakeven_episodes_usd|pos} episodes on cost"] },
        { label: "Cost per 1,000 episodes", agent: ["{compare.cost_per_1000_agent|usd}"], policy: ["{compare.cost_per_1000_caap|usd}, synthesis only"], compare: ["compare.cost_per_1000_agent", "compare.cost_per_1000_caap"], better: "lower" },
      ],
      speedLabel: "Speed multiple (agent time divided by policy time)",
    },
    projection: { chip: "PROJECTION, NOT MEASURED", perEpisode: "per episode" },
    supervisor: {
      title: { t: "Supervisor: when the policy could not finish", when: "supervisor.takeovers" } as Line,
      lines: [
        "Policy alone: {supervisor.policy_success}/{supervisor.episodes|pos} on {supervisor.backend}.",
        "With the supervisor: rescued {supervisor.rescued} of {supervisor.takeovers|pos} takeovers.",
        "Time per takeover (median): {supervisor.median_s|s}.",
        "Cost per takeover: {supervisor.usd_per_takeover|usd}.",
        "Cost spread over every episode: {supervisor.usd_per_episode|usd}.",
        { t: "The policy's own numbers never include a rescue.", when: "supervisor.takeovers" },
      ] as Line[],
    },
    seedCard: {
      title: "No-model baseline",
      lines: [
        "Scripted seed policy: {bench.seed_policy.success}/{bench.seed_policy.total|pos} in simulation at {bench.seed_policy.cycle_s|s}.",
        "Final policy: {policy.sim_success}/{policy.sim_total|pos} at {policy.median_time_s|s}.",
      ],
    },
    b: {
      title: "B. Coders compared on the same loop",
      sub: "One run per coder: same task, same seeds, same flags. Each figure is the median over that row's runs; Passed shows how many runs there were. The protocol is listed under the table.",
      closedNote: { t: "Closed models are benchmark baselines only.", when: "bench.rows[open_weights=false].model_key" } as Line,
      noModel: "No model: scripted seed policy",
      protocolTitle: "Protocol",
      columns: [
        { key: "model_key", label: "Model" },
        { key: "open_weights", label: "Weights" },
        { key: "passed", label: "Passed" }, // shown as passed/runs
        { key: "median_iters", label: "Iterations" },
        { key: "median_minutes", label: "Minutes" },
        { key: "usd_per_policy", label: "USD per working policy" },
        { key: "median_latency_s", label: "Latency per call (s)" },
        { key: "final_sim_success_median", label: "Final sim success" },
        { key: "final_cycle_s_median", label: "Final cycle time (s)" },
        { key: "reasoning", label: "Reasoning" },
        { key: "notes", label: "Notes" },
      ],
    },
    raw: { title: "Raw agent episodes", columns: ["success", "wall_s", "llm_s", "motion_s", "llm_calls", "usd", "placement", "error"] },
  },
};
```
````

**Check after build (B).** Open `/`: the first thing you read is the problem ("The robot is the cheap part."), then four number tiles (12.1x, 7.9 s, 0, 10/10 from the fixture), then the problem section with three cited tiles. Open `/run`: five version cards, a Play button that reveals them one by one. Open `/results`: Table A with the better value of each row marked, Table B with three rows (two open, one closed) plus the no-model row, and no supervisor card (the fixture has no takeover). Open `/?data=nulls`: the live agent, comparison and coder-comparison parts disappear, no zeros appear and nothing mentions closed models. The video areas show a neat "Recorded clip not available yet." placeholder (the videos arrive at 14:10).

---

## Block C: the 7-slide deck at `/slides`

````text
Continue the CaaP site. Steps A and B exist: data layer, design system, pages, and the components CompareTableA, BenchTableB, SeedCard, SupervisorCard, SpeedBars, IterationCards (with useReplay and the compact prop), FactTiles, ModelCards, VideoPlayer, Stat, Card, Chip, plus SITE and FACTS. This step builds /slides: the 7-slide, 5-minute pitch deck. Do not ask questions; list your assumptions at the end.

CONTENT: src/content/slides.ts (FILES section). Render every string through bindLine(); null strings are not rendered. Each slide shows its chip (a small "Criterion" label plus slide.chip) so judges see which of the six criteria it covers.

STAGE
- A fixed 1920x1080 canvas scaled with a CSS transform to fit the window, centred, letterboxed with --bg, so it looks identical at 1920x1080, 1366x768 and 16:10. Size everything inside in canvas pixels: title 80px, body 40px, nothing below 28px, big numbers 120-200px in mono. No nav or footer; the page does not scroll. Keep the bottom-right 220x72px corner empty (a platform badge may appear there).
- Inside the canvas: criterion chip top-left; top-right, when report.illustrative, the amber text ILLUSTRATIVE DATA: layout preview, not results; "n / 7" bottom-left; a 4px accent progress bar on the bottom edge.

KEYS (handle on window in the capture phase and call preventDefault; ignore when Ctrl, Alt or Meta is held and inside inputs)
ArrowRight, PageDown, Space: next. ArrowLeft, PageUp, Backspace: previous. Home, End. Digits 1-7 jump. F toggles fullscreen. N toggles notes. T shows or hides the timer. R resets the timer. V plays or pauses the videos of the current slide. P plays or stops the replay on the demo slide. ? or H toggles a help overlay listing these keys plus links to the PDF backup (/media/caap-slides.pdf) and the replay (/run, new tab). Esc closes overlays. Clicking the right or left 15% of the stage navigates (but not when the click lands on a video, button or link); swipe works on touch.
URL: ?s=n holds the slide number (read on load, updated with history.replaceState so there are no history entries). ?notes=1 opens with notes shown. ?print=1 is print mode.
NOTES (N): the stage scales to the top 60% of the window and a panel below shows the slide's time window and budget, each note sentence rendered with bindLine() (null ones skipped) as 22px paragraphs, and the next slide's title.
TIMER (T): a small pill at the top-right of the window (outside the stage), mm:ss counting down from 5:00. It starts the first time it is shown and keeps running while hidden; R resets it; amber under 1:00; coral with a "+" prefix after zero.
PRINT (@media print and ?print=1): all slides stacked, each exactly 1920x1080, @page { size: 1920px 1080px; margin: 0 }, break-after: page, print-color-adjust: exact, no chrome, no notes, each video replaced by its poster image (/media/{name}.jpg).
PHONES (under 768px wide): a vertical list, each slide as a scaled card followed by its notes.
MOTION: 150ms fade between slides, none under prefers-reduced-motion. Never autoplay.

LAYOUTS (fields are body.* in slides.ts)
1 problem: FactTiles for body.facts in a row (value 120px accent mono, label 32px, source 28px muted), then body.statement at 48px and body.measured at 36px.
2 solution: left a mono prompt box showing taskLabel and task; an arrow; right the numbered flow list, then result, file (mono chip) and runtime; bottom persona with the personaChip.
3 demo: two VideoPlayers side by side, 880px wide (agent_clip left, policy_run right, titles agentTitle and policyTitle); if the agent clip is missing the policy video is centred and larger. Under them <IterationCards compact /> as a strip driven by useReplay (P key), then body.ladder, and a "replayLink" button to /run in a new tab.
4 models: left <ModelCards compact />; right the body.flow as a vertical chain of boxes with body.flowNote as a small muted line under it; bottom body.usage, body.closed (only when present) and body.tools.
5 advantage: left (needs hasAgent) body.aTitle, a Stat of compare.speedup, SpeedBars and the body.a lines; right: with table B (hasBench) body.bTitle and <BenchTableB compact />, whose last row is the no-model row; with only a no-model row (hasSeed) a <SeedCard compact /> showing body.seedTitle, body.seed and body.seedVsFinal; otherwise nothing and the left side takes the full width. With hasSupervisor one slim full-width row under both sides: <SupervisorCard compact /> showing body.supTitle and the body.sup lines next to each other. Bottom body.guard. If none of these has data show "Results are not available yet."
6 responsible: the six SITE.responsible.items as a 3x2 grid of cards numbered 01-06.
7 company: three columns from body.groups (title, optional chip, lines); under them body.ask when it is a non-empty string (it is optional); a footer row with https://github.com/rokbenko/caap and window.location.origin in mono.

DO NOT BUILD: a slide library (reveal.js and similar), iframes, auto-advance, autoplay, external fonts or scripts, animations beyond the fade.

DONE WHEN: with the fixture, /slides shows slide 1 of 7 filling the window at 1366x768 and 1920x1080; arrows, F, N, T, R, V, P and ? work; every slide shows its criterion chip; /slides?s=4 opens slide 4; /slides?print=1 previews exactly 7 pages; with ?data=nulls slide 5 shows only table A and says nothing about coders or closed models. Slide 5 shows the supervisor row only with ?data=supervisor.

----- SPLIT -----

FILES. Create exactly this file.

FILE src/content/slides.ts
```ts
// src/content/slides.ts
// The 7-slide pitch (5:00 including the demo). Every string is a template filled from report.json by bindLine();
// a string with a missing value is NOT rendered, and a { t, when } line is skipped unless `when` holds something.
// Notes are first person; [brackets] are stage directions.
import type { Line } from "@/lib/bind";

export const CRITERIA = [
  "Product and user value",
  "Problem and company potential",
  "Technical execution and Token Factory use",
  "Measurable model advantage",
  "Demo clarity",
  "Responsible design",
] as const;

export interface Slide {
  id: string;
  chip: string; // the judging criterion this slide covers (exact name from CRITERIA)
  time: string; // window in the 5:00 pitch
  seconds: number; // time budget
  title: string;
  body: Record<string, unknown>; // slide-specific named fields (strings, Lines, arrays), see the layout list
  notes: Line[]; // one sentence per entry
}

export const SLIDES: Slide[] = [
  {
    id: "problem",
    chip: "Problem and company potential",
    time: "0:00-0:40",
    seconds: 40,
    title: "The robot is the cheap part.",
    body: {
      facts: ["ifr", "shah", "amp1"],
      statement: "An LLM in the loop makes the arm wait.",
      measured: "Measured here: {agent.median_wall_s|s} per successful agent episode, {agent.median_llm_s|s} of it waiting for the LLM ({agent.backend}).",
    },
    notes: [
      "The robot arm is the cheap part.",
      "Integration generally costs {fact.shah.value} the robot, says MIT's Julie Shah; a second-hand figure, no study named.",
      "{fact.ifr.value} industrial robots were installed in 2025, so this work repeats at scale.",
      "The obvious fix is an LLM that steers the arm live, but then the arm waits: Apple's AMP1 spent {fact.amp1.reasoning} of its {fact.amp1.total} seconds per successful real-world episode reasoning.",
      "I measured that live loop with the same model, {agent.backend} backend: {agent.median_wall_s} seconds per successful episode, {agent.median_llm_s} of them waiting for the model.",
    ],
  },
  {
    id: "solution",
    chip: "Product and user value",
    time: "0:40-1:10",
    seconds: 30,
    title: "A sentence in. Reviewable code out.",
    body: {
      taskLabel: "Task",
      task: "{task.text}",
      flow: ["Write", "Check", "Test for real", "Speed up", "Run forever"],
      result: "The result is a file an integrator can read, diff and approve.",
      file: "{policy.path}",
      runtime: "The policy makes {policy.llm_calls} LLM calls at run time.",
      persona: "For automation integrators serving small manufacturers.",
      personaChip: "Hypothesis, not validated",
    },
    notes: [
      "CaaP uses the LLM at build time.",
      "One sentence in: {task.text}",
      "An open model on Nebius Token Factory writes a Python policy, tested in simulation and on the arm.",
      "What comes out is a file an integrator can read and approve, and it runs with {policy.llm_calls} LLM calls.",
      "The customer, an automation integrator, is a hypothesis, not validated.",
    ],
  },
  {
    id: "demo",
    chip: "Demo clarity",
    time: "1:10-2:40",
    seconds: 90,
    title: "Replay, arm, numbers",
    body: {
      agentTitle: "Live LLM agent (same model)",
      policyTitle: "Frozen CaaP policy",
      ladder: "First correct version: {policy.first_time_s|s}. Final policy: {policy.median_time_s|s}. Physical floor: {policy.floor_s|s}.",
      replayLink: "Open the full replay",
    },
    notes: [
      "Three beats. First, the replay. [Press P.] Each card is a version the model wrote.",
      "Version 1 passed {synthesis.versions[0].sim_success} of {synthesis.versions[0].sim_total} simulated rollouts.",
      "[If a refusal chip is visible, point at it.] The safety layer rejected that motion before the arm moved, and a later version repaired it.",
      "The final policy passes {policy.sim_success} of {policy.sim_total}.",
      "Second, the arm. [Press V. If the agent clip is missing, skip it and say the agent baseline is on the results slide.]",
      "On the left, the live agent: the arm waits while the model thinks. On the right, the frozen policy: {policy.median_time_s} seconds per episode, no model in the loop.",
      "Third, the numbers. The first correct version took {policy.first_time_s} seconds. The final policy takes {policy.median_time_s}. The physical floor at maximum speed is {policy.floor_s}.",
      "On the real arm it succeeded {policy.real_success} times out of {policy.real_total|pos}.",
    ],
  },
  {
    id: "models",
    chip: "Technical execution and Token Factory use",
    time: "2:40-3:20",
    seconds: 40,
    title: "Open models on Nebius Token Factory",
    body: {
      flow: ["Task sentence", "LLM on Token Factory", "Allow-list sandbox", "Simulation gate", "Safety layer", "Arm"],
      flowNote: "If the policy gets stuck, a supervisor model can take over, through the same sandbox and safety layer.",
      usage: "{synthesis.llm_calls|pos} LLM calls, {synthesis.tokens_in|k} tokens in, {synthesis.tokens_out|k} out, {synthesis.usd|usd} for the whole synthesis.",
      closed: { t: "Closed models: benchmark baselines only.", when: "models[open_weights=false].key" } as Line,
      tools: "Claude Code wrote the repository. Lovable generated this deck.",
    },
    notes: [
      "Everything in the product path runs on open weights on Nebius Token Factory.",
      "Nemotron 3.5 Super VL writes and revises the code, judges camera images, steers the live agent, and takes over when the policy gets stuck, at {models[key=nemotron_super_vl_nebius].price_in|usd} in and {models[key=nemotron_super_vl_nebius].price_out|usd} out per million tokens.",
      { t: "Nemotron 3.5 Lightning is the fast, text-only role.", when: "models[key=nemotron_lightning_nebius].key" },
      { t: "Why more than one? Different jobs, different price and speed.", when: "models[1].key" },
      { t: "Closed models are benchmark baselines only.", when: "models[open_weights=false].key" },
      "Claude Code wrote the repository, and Lovable generated this deck.",
      "The whole synthesis used {synthesis.llm_calls} calls, {synthesis.tokens_in|k} tokens in, {synthesis.tokens_out|k} out, {synthesis.usd|usd}.",
    ],
  },
  {
    id: "advantage",
    chip: "Measurable model advantage",
    time: "3:20-4:10",
    seconds: 50,
    title: "Measured, not claimed",
    body: {
      aTitle: "A. Live agent against frozen policy",
      a: [
        "{agent.median_wall_s|s} against {policy.median_time_s|s} per successful episode.",
        "Speed multiple: {compare.speedup|x}.",
        "LLM calls per episode: {agent.calls_per_episode} against {policy.llm_calls}.",
        "Break-even after {compare.breakeven_episodes_time|pos} episodes on time.",
      ] as Line[],
      bTitle: { t: "B. Coders compared on the same loop", when: "bench.rows" } as Line,
      seedTitle: "No model: the scripted seed policy",
      seed: "Scripted seed policy: {bench.seed_policy.success}/{bench.seed_policy.total|pos} at {bench.seed_policy.cycle_s|s}.",
      seedVsFinal: "Final policy: {policy.sim_success}/{policy.sim_total|pos} at {policy.median_time_s|s}.",
      supTitle: { t: "Supervisor: when the policy could not finish", when: "supervisor.takeovers" } as Line,
      sup: [
        "Policy alone: {supervisor.policy_success}/{supervisor.episodes|pos} on {supervisor.backend}.",
        "With the supervisor: rescued {supervisor.rescued} of {supervisor.takeovers|pos} takeovers.",
        "Cost per takeover: {supervisor.usd_per_takeover|usd}.",
        "Cost spread over every episode: {supervisor.usd_per_episode|usd}.",
      ] as Line[],
      guard: "If a baseline wins a row, the table shows it.",
    },
    notes: [
      "Measured, not claimed.",
      "A: the same model steering the arm live, against its own frozen code. {agent.median_wall_s} seconds per successful episode against {policy.median_time_s}, a multiple of {compare.speedup|x}.",
      "{agent.calls_per_episode} model calls per episode against {policy.llm_calls}.",
      "Per thousand episodes that is {compare.cost_per_1000_agent|usd} for the agent against {compare.cost_per_1000_caap|usd} for the policy, synthesis only.",
      "The synthesis cost {synthesis.usd|usd} and {synthesis.minutes|min} once, and it breaks even after {compare.breakeven_episodes_time|pos} episodes on time.",
      { t: "The supervisor rescued {supervisor.rescued} of {supervisor.takeovers} takeovers.", when: "supervisor.takeovers" },
      { t: "B: the coders compared on the same loop. [Point at the table and read the row that matters: iterations, minutes, dollars per working policy.]", when: "bench.rows" },
      "And the no-model row: the scripted seed policy scores {bench.seed_policy.success} of {bench.seed_policy.total} at {bench.seed_policy.cycle_s} seconds, against {policy.sim_success} of {policy.sim_total} for the final policy.",
      "If a baseline wins a row, the table shows it.",
    ],
  },
  {
    id: "responsible",
    chip: "Responsible design",
    time: "4:10-4:35",
    seconds: 25,
    title: "Guardrails at every step",
    body: {},
    notes: [
      "Guardrails at every step.",
      "Generated code runs only in an allow-list sandbox, every motion can be refused before it reaches the arm, and a policy must clear the simulation gate first.",
      "A keyboard e-stop, and a human key before every takeover on the arm.",
      "The final policy makes {policy.llm_calls} LLM calls, so it is fixed code you can audit.",
      "Closed-model use is disclosed.",
    ],
  },
  {
    id: "company",
    chip: "Problem and company potential",
    time: "4:35-5:00",
    seconds: 25,
    title: "Why this could be a company",
    body: {
      groups: [
        {
          title: "Hypothesis",
          chip: "Hypothesis, not validated",
          lines: [
            "Customer: automation integrators serving small manufacturers.",
            "Pricing idea: a per-cell licence or usage-based synthesis.",
          ],
        },
        {
          title: "Why a company",
          lines: [
            "Every cell an integrator ships is a program someone must write and maintain.",
            "Here: {synthesis.minutes|pos|min} and {synthesis.usd|usd} from first draft to final policy.",
          ],
        },
        {
          title: "Next",
          lines: [
            "RoboLab-120 with a held-out-seed protocol. The public leaderboard currently pauses submissions.",
            "More arms, and new tasks as new YAML files.",
          ],
        },
      ],
      // OPTIONAL: delete the next line (or set it to "") and the Ask disappears from slide 7.
      ask: "Ask: short conversations with automation integrators to test this hypothesis.",
    },
    notes: [
      "Why a company: every cell an integrator ships is a program someone must write and maintain.",
      "CaaP makes the first working version fast, {synthesis.minutes|pos|min} and {synthesis.usd|usd} here, and leaves code you can audit.",
      "The customer, an automation integrator, and the pricing idea, a per-cell licence or usage-based synthesis, are hypotheses, not validated.",
      "Next: RoboLab-120, more arms, more tasks.",
      "Everything is open at github.com/rokbenko/caap. Thank you.",
    ],
  },
];
```
````

**Check after build (C).** Open `/slides`, click once on the page, press the right arrow six times: seven slides, each with a criterion chip (all six criteria appear). Press `F` (fullscreen), `N` (notes appear below the slide), `T` (a 5:00 timer starts), `?` (help). Resize the window to 1366x768: the slide stays 16:9 with bars. Open `/slides?print=1` and press Ctrl+P: seven pages.

---

## Block D: polish and acceptance checks

````text
Polish and verify the CaaP site. Do NOT add features, change copy or redesign anything. Fix what fails with the smallest change and report. Do not ask questions.

1. QA data. Create public/data/report.nulls.json (a copy of report.json with agent, compare and bench set to null and every model with open_weights false removed from models), public/data/report.seedonly.json (a copy of report.json with bench.rows set to [] and the closed model removed from models, keeping bench.seed_policy) and public/data/report.empty.json containing exactly {"schema": 1, "illustrative": true}. Create also public/data/report.supervisor.json: a copy of report.json with "illustrative": true and this dummy block added: "supervisor": {"model_key": "nemotron_super_vl_nebius", "backend": "sim", "episodes": 2, "policy_success": 1, "takeovers": 1, "rescued": 1, "median_s": 1, "usd_per_takeover": 1, "usd_per_episode": 0.5, "calls_per_takeover": 1, "triggers": {"failed": 1}, "rows": []}. Check ?data=nulls, ?data=seedonly and ?data=empty on every route: no crash, no zero or "undefined" or "NaN" for missing data, sections hidden, the banner still shown, no mention of a coder comparison or of closed models when there is no table B (seedonly keeps only the no-model card). ?data=missing shows the error panel with Retry. ?data=supervisor shows the supervisor card on /results and its row on slide 5, and no other QA file shows them.
2. Numbers audit. Search every file in src/ except src/content/facts.ts for digits in JSX text, strings and template literals. Allowed: digits inside proper names (SO-101, Nemotron 3.5, RoboLab-120, AMP1, arXiv ids), dates, units ("per 1M tokens", "per 1,000 episodes"), CSS and Tailwind classes, array indexes in binding paths, the keyboard digits 1-7, and the 300-second timer. Everything else must come from bind() or fmt(). Replace any other number.
3. Console. Open /, /run, /results and /slides, each also with ?data=nulls: zero errors and zero warnings (React keys, deprecated APIs, failed requests other than the optional /media files).
4. Network. After load, only same-origin requests (plus /media files when present). No Google Fonts, CDN or analytics requests. Leave Lovable's own tags in index.html untouched and list any third-party request that remains.
5. Responsive. Check 375px, 768px, 1366x768 and 1920x1080: no horizontal page scroll (tables scroll inside their container), tap targets at least 44px, text at least 14px outside /slides.
6. Private window. No required localStorage, sessionStorage or cookie; wrap any storage use in try/catch; no service worker; no login prompt.
7. Head. Title "CaaP: Code as a Policy", a meta description, theme-color #0B0D10, lang="en", the inline SVG favicon. Remove the default Lovable title, description, author, og:image and twitter tags, and add no image tags.
8. Accessibility. Visible focus ring, labels on icon buttons, alt text, AA contrast, prefers-reduced-motion respected, headings in order, video elements with a text fallback.
9. Videos. Muted, controls, playsInline, preload="metadata", poster; a neat placeholder when the file is missing; no autoplay anywhere.
10. Slides. Arrows, PageDown, F, N, T, R, V, P, ? and Esc work; ?s=n updates without adding history entries; /slides?print=1 previews exactly 7 pages, one slide per page, dark background kept; at 1366x768 the stage is letterboxed, not cropped.
11. No mixed content: no http:// URL anywhere in the code. All external links open in a new tab with rel="noopener noreferrer".
12. NotFound works and links home.

Finish with a table: check number, PASS or FAIL, what you changed. Do not claim PASS for anything you did not test.
````

**Check after build (D).** Read Lovable's table. Any FAIL: use the matching fix-it snippet below. Open `/results?data=supervisor`: the supervisor card shows the dummy values of that file, and `/results` without it has no such card. Then run the incognito list in [CHECKLIST.md](CHECKLIST.md) on the published site.

---

## Fix-it snippets

Short follow-ups to paste into the chat when a specific thing goes wrong. Use these instead of the generic "Try to fix" button, which tends to rewrite more than it should.

**F1. A deep link such as /slides gives a 404 on the published site (but works from inside the app).**

````text
Deep links fail on the published site. Switch React Router from BrowserRouter to HashRouter so every URL works on any static host. Update all internal links and the NotFound link, and keep the slide number, notes and print state in the query string inside the hash (for example /#/slides?s=4&print=1). Keep the routes and everything else unchanged.
````

(After this, the public URLs are `https://<site>.lovable.app/#/slides` and so on. Use those in the form and in the checklists.)

**F2. A hard-coded number was found.**

````text
In <file> the number <value> is hard-coded. Replace it with a bind() or fmt() call on the matching report.json field (or a FACTS entry if it is an external fact). Change nothing else.
````

**F3. A console error or warning.**

````text
The browser console shows: <paste the message>. Fix it with the smallest possible change, tell me the cause in one sentence, and do not change copy, layout or the data layer.
````

**F4. A section shows 0, "n/a" blocks, "undefined" or "NaN" when data is missing.**

````text
Section <name> shows <what> when its data is missing (test with ?data=nulls). Hide that whole section, heading included, when its availability helper is false. Table cells may show "n/a", nothing else may. Change nothing else.
````

**F5. A video shows the placeholder although the file exists.**

````text
The file /media/<name>.mp4 exists in public/media but the player shows the placeholder. Check the path (lowercase, exact name), the <source> type video/mp4 and the error handlers. The placeholder must appear only on a real error event, not while the video is loading. Change nothing else.
````

**F6. The slide does not fill the window or is cropped.**

````text
On /slides the 1920x1080 stage must scale to fit the window with transform: scale(min(width/1920, height/1080)), centred, letterboxed, never cropped, at 1366x768, 1920x1080 and 16:10. Also check that notes mode shrinks the stage to the top 60% without overlap. Change nothing else.
````

**F7. The site was built from an older version of this pack, without the supervisor.**

First replace five files with the versions in this pack, by paste or by a commit to the synced repository: `src/types/report.ts`, `src/lib/report.ts` and `src/lib/availability.ts` (block A), `src/content/site.ts` (block B), `src/content/slides.ts` (block C). Do not send `public/data/report.json` again. Then paste this, and after it block D once more (it makes the QA file).

````text
report.json may now hold an optional supervisor object, and the types, report, availability, site and slides files know it. Build only what uses the new fields. (1) Export SupervisorCard with a compact prop. On /results it stands directly under table A and shows SITE.results.supervisor, the title and one row per line. (2) On slide 5 add one slim full-width row under both sides: <SupervisorCard compact /> with body.supTitle and the body.sup lines next to each other. (3) On slide 4 add body.flowNote as a small muted line under the chain. (1) and (2) need hasSupervisor and disappear completely without it. Render every string through bindLine(). Change nothing else.
````
