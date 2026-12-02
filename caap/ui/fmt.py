"""Number and time formatting shared by the terminal UI, the report and the site.

Pure stdlib, no Rich. These helpers only *format* values they are given: every number still comes
from the events or from `ReportData` (claim guard)."""

from __future__ import annotations

import time
from typing import Any


def tokens(n: float | int | None) -> str:
    """41200 -> '41.2k', 3100 -> '3.1k', 850 -> '850', 1_200_000 -> '1.2M'."""
    if n is None:
        return "-"
    n = float(n)
    if abs(n) >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if abs(n) >= 1_000:
        return f"{n / 1_000:.1f}k"
    return f"{n:.0f}"


def usd(x: float | int | None) -> str:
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


def secs(x: float | int | None, *, digits: int = 1) -> str:
    """14.82 -> '14.8 s'."""
    if x is None:
        return "-"
    return f"{float(x):.{digits}f} s"


def minutes(m: float | int | None) -> str:
    """11.7 -> '11.7 min'."""
    if m is None:
        return "-"
    return f"{float(m):.1f} min"


def duration(s: float | int | None) -> str:
    """702 -> '11 min 42 s', 42 -> '42 s', 3720 -> '1 h 02 min'."""
    if s is None:
        return "-"
    s = max(0.0, float(s))
    if s < 60:
        return f"{s:.0f} s"
    if s < 3600:
        return f"{int(s // 60)} min {int(round(s % 60)):02d} s".replace(" 60 s", " 59 s")
    return f"{int(s // 3600)} h {int((s % 3600) // 60):02d} min"


def clock(s: float | int | None) -> str:
    """Elapsed seconds as MM:SS (HH:MM:SS from one hour)."""
    s = max(0, int(s or 0))
    if s >= 3600:
        return f"{s // 3600:d}:{(s % 3600) // 60:02d}:{s % 60:02d}"
    return f"{s // 60:02d}:{s % 60:02d}"


def ratio(x: float | int | None) -> str:
    """12.13 -> '12.1x'."""
    if x is None:
        return "-"
    return f"{float(x):.1f}x"


def count(n: float | int | None) -> str:
    if n is None:
        return "-"
    if float(n) == int(n):
        return f"{int(n):,}"
    return f"{float(n):,.1f}"


def num(x: float | int | None, digits: int = 1) -> str:
    """A number without trailing zeros: 8.0 -> '8', 0.5 -> '0.5'."""
    if x is None:
        return "-"
    text = f"{float(x):.{digits}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def plural(n: float | int | None, word: str) -> str:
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


def refusal(key: str) -> str:
    """'too_fast@3' -> 'too_fast @ step 3'."""
    if "@" in key:
        reason, _, step = key.partition("@")
        return f"{reason} @ step {step}"
    return key
