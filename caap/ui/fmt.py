"""Number and time formatting shared by the terminal UI, the report and the site.

Pure stdlib, no Rich. These helpers only *format* values they are given: every number still comes
from the events or from `ReportData` (claim guard)."""

from __future__ import annotations

import re
import time
from typing import Any

# A full stop ends a sentence only before whitespace or the end ("0.4 cm", "x≈0.16" and "e.g. " do not).
_SENTENCE_END = re.compile(r"(?<!\be\.g)(?<!\bi\.e)(?<!\bvs)(?<!\betc)\.(?=\s|$)|[!?](?=\s|$)")
_BULLET = re.compile(r"^\s*(?:[-*•]+|\d+[.)])\s+")


def tokens(n: float | None) -> str:
    """41200 -> '41.2k', 3100 -> '3.1k', 850 -> '850', 1_200_000 -> '1.2M'."""
    if n is None:
        return "-"
    n = float(n)
    if abs(n) >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if abs(n) >= 1_000:
        return f"{n / 1_000:.1f}k"
    return f"{n:.0f}"


def usd(x: float | None) -> str:
    """0.002 -> '$0.002', 0.14 -> '$0.14', 31 -> '$31.00', 0 -> '$0'."""
    if x is None:
        return "-"
    x = float(x)
    if x == 0:
        return "$0"
    if abs(x) < 0.001:
        return f"${x:.4f}"
    if abs(x) < 1:
        text = f"{x:.3f}"
        if text.endswith("0"):  # 0.140 -> 0.14, but keep 0.031 and 0.002
            text = text[:-1]
        return f"${text}"
    return f"${x:,.2f}"


def secs(x: float | None, *, digits: int = 1) -> str:
    """14.82 -> '14.8 s'."""
    if x is None:
        return "-"
    return f"{float(x):.{digits}f} s"


def minutes(m: float | None) -> str:
    """11.7 -> '11.7 min'."""
    if m is None:
        return "-"
    return f"{float(m):.1f} min"


def duration(s: float | None) -> str:
    """702 -> '11 min 42 s', 42 -> '42 s', 3720 -> '1 h 02 min'."""
    if s is None:
        return "-"
    s = max(0.0, float(s))
    if s < 60:
        return f"{s:.0f} s"
    if s < 3600:
        return f"{int(s // 60)} min {round(s % 60):02d} s".replace(" 60 s", " 59 s")
    return f"{int(s // 3600)} h {int((s % 3600) // 60):02d} min"


def clock(s: float | None) -> str:
    """Elapsed seconds as MM:SS (HH:MM:SS from one hour)."""
    s = max(0, int(s or 0))
    if s >= 3600:
        return f"{s // 3600:d}:{(s % 3600) // 60:02d}:{s % 60:02d}"
    return f"{s // 60:02d}:{s % 60:02d}"


def ratio(x: float | None) -> str:
    """12.13 -> '12.1x'."""
    if x is None:
        return "-"
    return f"{float(x):.1f}x"


def count(n: float | None) -> str:
    if n is None:
        return "-"
    if float(n) == int(n):
        return f"{int(n):,}"
    return f"{float(n):,.1f}"


def num(x: float | None, digits: int = 1) -> str:
    """A number without trailing zeros: 8.0 -> '8', 0.5 -> '0.5'."""
    if x is None:
        return "-"
    text = f"{float(x):.{digits}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def plural(n: float | None, word: str) -> str:
    """plural(1, 'episode') -> 'episode', plural(8, 'episode') -> 'episodes'."""
    return word if n is not None and round(float(n)) == 1 else f"{word}s"


def fraction(success: int | None, total: int | None) -> str:
    if success is None or total is None:
        return "-"
    return f"{success}/{total}"


def wall_time(ts: float | None) -> str:
    """Local HH:MM:SS of an event timestamp."""
    return time.strftime("%H:%M:%S", time.localtime(ts if ts is not None else time.time()))


def trunc(text: Any, limit: int = 200, ellipsis: str = "...") -> str:
    """Single-line truncation for long values (CrewAI truncates arguments at 200 chars)."""
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - len(ellipsis))].rstrip() + ellipsis


def short_change(text: Any, limit: int = 70, ellipsis: str = "…") -> str:
    """One short line from a model's CHANGES bullet: its first sentence (cut at the first full stop,
    which is dropped), or at most `limit` characters ending in `ellipsis`, cut at a word. The full
    text stays in REPORT.md and report.json; this is only for table cells and tree lines."""
    one_line = _BULLET.sub("", " ".join(str(text).split()), count=1)
    if not one_line:
        return ""
    end = _SENTENCE_END.search(one_line)
    sentence = one_line[: end.start()] if end else one_line
    sentence = sentence.rstrip(" ,;:")
    if len(sentence) <= limit:
        return sentence
    room = max(1, limit - len(ellipsis))
    cut = sentence[:room]
    space = cut.rfind(" ")
    if space >= room * 0.6:  # break at a word unless that throws away most of the line
        cut = cut[:space]
    return cut.rstrip(" ,;:(") + ellipsis


def refusal(key: str) -> str:
    """'too_fast@3' -> 'too_fast @ step 3'."""
    if "@" in key:
        reason, _, step = key.partition("@")
        return f"{reason} @ step {step}"
    return key


def pretty_model(model_id: str) -> str:
    """'claude-sonnet-5-5' -> 'Claude Sonnet 5.5', 'nvidia/Nemotron-3_5-Lightning' -> 'Nemotron 3.5 Lightning'."""
    name = model_id.split("/")[-1].replace("_", ".")
    out: list[str] = []
    for word in re.split(r"[-\s]+", name):
        if out and word.isdigit() and re.fullmatch(r"\d+(\.\d+)*", out[-1]):
            out[-1] = f"{out[-1]}.{word}"  # 5 5 -> 5.5
        elif word.islower():
            out.append(word.capitalize())
        else:
            out.append(word)
    return " ".join(out)
