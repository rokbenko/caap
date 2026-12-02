"""The ONLY place with colours, glyphs, box style and widths for the terminal UI.

Colour carries state (same idea as CrewAI): cyan started, yellow in progress, green done, coral
failed, magenta for LLM calls, dim grey for ids and hints. NVIDIA green is the brand accent
(Nemotron-first). Everything else in `caap/ui` imports from here and never hard-codes a colour,
a glyph or a width.

Glyphs are single-width (no emoji with variation selectors: they misalign on Windows). At most
one emoji, only in a panel title. A parallel ASCII table is used for non-UTF-8 and legacy Windows
consoles, and for `--ui plain`.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from rich import box
from rich.box import Box

# --------------------------------------------------------------------------- palette
# Hex colours: Rich downgrades them on 256-colour and 16-colour terminals.
ACCENT = "#76B900"  # NVIDIA green: brand, header and result borders, phase rules
INFO = "#3CC8E6"  # cyan: started, commands to copy, neutral facts
PROGRESS = "#F5C542"  # yellow: in progress
DONE = ACCENT  # green: done (same hue as the brand on purpose: one green, not two)
FAIL = "#FF5A50"  # coral: failed (CrewAI's failure colour)
WARN = "#FF9F1C"  # orange: warnings
LLM = "#D670E0"  # magenta: LLM calls, model names
MUTED = "#8B949E"  # dim grey: ids, hints, separators, tree guides
TEAL = "#1F7982"  # CrewAI's success teal, kept for reference (not used by default)

# Light/dark safe: labels use the terminal's own foreground (bold), never a hard white.
LABEL = "bold"
VALUE = ""  # default foreground
KEYCAP = f"bold {PROGRESS} on #30363d"

# Ready-made style strings (Rich parses these anywhere: Text, Panel, Table).
S_ACCENT = f"bold {ACCENT}"
S_DONE = f"bold {DONE}"
S_FAIL = f"bold {FAIL}"
S_WARN = f"bold {WARN}"
S_INFO = INFO
S_PROGRESS = PROGRESS
S_LLM = LLM
S_MUTED = MUTED
S_TITLE = "bold"

# Terminal recording (terminal.svg / terminal.html): dark, calm, high contrast.
EXPORT_BG = "#0d1117"
EXPORT_FG = "#e6edf3"
EXPORT_NORMAL = (
    "#484f58",  # black
    "#ff7b72",  # red
    "#76B900",  # green
    "#e3b341",  # yellow
    "#79c0ff",  # blue
    "#d2a8ff",  # magenta
    "#3CC8E6",  # cyan
    "#b1bac4",  # white
)
EXPORT_BRIGHT = (
    "#6e7681",
    "#ffa198",
    "#9ad62b",
    "#f2cc60",
    "#a5d6ff",
    "#e2c5ff",
    "#76e3ea",
    "#f0f6fc",
)

# --------------------------------------------------------------------------- widths and caps
WIDTH = 100  # top-level blocks never grow wider than this, however wide the terminal
PADDING = (1, 2)  # panel padding, as in CrewAI
INDENT = 1  # left indent of the iteration tree
CHILD_INDENT = 5  # children of a version line start under its label
LABEL_W = 9  # width of "Task", "Coder", ... in key/value panels
BAR_W = 10  # sim bar: one cell per seed up to this many
DIFF_LINES = 25
TRUNCATE = 200  # long values (arguments, errors) are cut here
MAX_CHANGES = 6
MAX_FAILURES = 2
REFRESH_HZ = 12  # Live refresh rate; also the spinner speed

PANEL_ORDER = ("Setup", "Robot", "Simulation", "Policy loop", "Results")  # caap --help order

# --------------------------------------------------------------------------- glyphs


@dataclass(frozen=True)
class Glyphs:
    ok: str
    fail: str
    warn: str
    info: str
    arrow: str  # ▸ lessons, hints, next steps
    dot: str  # ● change bullets
    diamond: str  # ◆ section marks
    pending: str
    branch: str  # tree: child with siblings below
    last: str  # tree: last child
    pipe: str  # tree: continuation
    hline: str
    heavy: str  # phase rule
    sep: str  # " · " separator
    times: str
    ellipsis: str
    degree: str
    to: str
    bar_full: str
    bar_fail: str
    bar_empty: str
    spark: str  # ramp, lowest to highest
    spinner: str  # frames
    emoji: bool  # emoji allowed in panel titles


UNICODE = Glyphs(
    ok="✔",
    fail="✖",
    warn="⚠",
    info="●",
    arrow="▸",
    dot="●",
    diamond="◆",
    pending="○",
    branch="├─",
    last="╰─",
    pipe="│",
    hline="─",
    heavy="━",
    sep="·",
    times="×",
    ellipsis="…",
    degree="°",
    to="→",
    bar_full="█",
    bar_fail="░",
    bar_empty="░",
    spark="▁▂▃▄▅▆▇█",
    spinner="⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏",
    emoji=True,
)

ASCII = Glyphs(
    ok="+",
    fail="x",
    warn="!",
    info="*",
    arrow=">",
    dot="*",
    diamond="*",
    pending="o",
    branch="|-",
    last="`-",
    pipe="|",
    hline="-",
    heavy="=",
    sep="|",
    times="x",
    ellipsis="...",
    degree=" deg",
    to="->",
    bar_full="#",
    bar_fail="-",
    bar_empty=".",
    spark="._-~=+*#",
    spinner="|/-\\",
    emoji=False,
)

_active: Glyphs = UNICODE


def g() -> Glyphs:
    """The glyph set in use. Components call this at render time, never at import time."""
    return _active


def use_ascii(flag: bool) -> None:
    """Switch the whole UI to the ASCII table (done by `make_console` for legacy consoles)."""
    global _active
    _active = ASCII if flag else UNICODE


def is_ascii() -> bool:
    return _active is ASCII


def spin(now: float | None = None) -> str:
    """The current spinner frame. Stateless: re-rendering the Live view advances it."""
    frames = _active.spinner
    t = time.monotonic() if now is None else now
    return frames[int(t * REFRESH_HZ) % len(frames)]


def panel_box() -> Box:
    return box.ASCII if is_ascii() else box.ROUNDED


# Borderless table with only a rule under the header: SIMPLE_HEAD drawn with hyphens.
ASCII_HEAD = Box(
    "    \n"
    "    \n"
    " -- \n"
    "    \n"
    "    \n"
    "    \n"
    "    \n"
    "    \n",
    ascii=True,
)


def table_box() -> Box:
    return ASCII_HEAD if is_ascii() else box.SIMPLE_HEAD


_ASCII_MAP = str.maketrans(
    {
        "·": "-", "•": "-", "—": "-", "–": "-", "→": "->", "←": "<-", "…": "...", "×": "x",
        "°": " deg", "’": "'", "‘": "'", "“": '"', "”": '"', "✔": "+", "✖": "x", "⚠": "!",
        "▸": ">", "●": "*", "◆": "*", "─": "-", "━": "=", "│": "|", "█": "#", "░": ".",
    }
)


def ascii_text(text: object) -> str:
    """Always ASCII: typographic glyphs map to look-alikes, anything else becomes '?'."""
    return str(text).translate(_ASCII_MAP).encode("ascii", "replace").decode("ascii")


def safe(text: object) -> str:
    """Text from the outside world (LLM output, errors) made safe for the active charset."""
    return ascii_text(text) if is_ascii() else str(text)


def title(text: str, emoji: str = "") -> str:
    """A panel title. At most one emoji, never with a variation selector, dropped in ASCII mode."""
    if emoji and _active.emoji:
        return f"{emoji} {text}"
    return text


# --------------------------------------------------------------------------- vocabulary

# phase name (events.PhaseStarted.name) -> (title, subtitle)
PHASES: dict[str, tuple[str, str]] = {
    "correctness": ("CORRECTNESS", "simulation"),
    "real": ("REAL ADAPTATION", "arm with camera feedback"),
    "speed": ("SPEED", "shorter durations, re-checked in sim"),
    "bench": ("BENCH", "open vs closed coders, sim only"),
    "agent": ("LIVE AGENT BASELINE", "the same model steering the arm"),
}

# LLMCall purpose/role -> (present participle, past tense)
LLM_VERBS: dict[str, tuple[str, str]] = {
    "code": ("writing", "written"),
    "revise": ("revising", "revised"),
    "judge": ("judging", "judged"),
    "triage": ("triaging", "triaged"),
    "agent": ("thinking", "answered"),
}

STATUS_STYLE = {
    "pass": (DONE, "ok"),
    "warn": (WARN, "warn"),
    "fail": (FAIL, "fail"),
}
