"""One place that builds the Rich console for every command.

`make_console(opts)` honours --no-color, NO_COLOR, --ui plain, non-TTY output, --json (nothing
fancy, nothing on stdout) and non-UTF-8 or legacy Windows consoles (ASCII boxes and glyphs). The
console records (record=True) so a finished command can be exported to terminal.svg / terminal.html
without any CDN font.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import IO, Any

from rich.console import Console
from rich.terminal_theme import TerminalTheme

from caap.ui import theme


def _rgb(hex_colour: str) -> tuple[int, int, int]:
    h = hex_colour.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


TERMINAL_THEME = TerminalTheme(
    _rgb(theme.EXPORT_BG),
    _rgb(theme.EXPORT_FG),
    [_rgb(c) for c in theme.EXPORT_NORMAL],
    [_rgb(c) for c in theme.EXPORT_BRIGHT],
)

_FONT_STACK = '"Cascadia Mono", "Cascadia Code", Consolas, "DejaVu Sans Mono", Menlo, monospace'


def _svg_template() -> str | None:
    """Rich's SVG template without the two @font-face blocks that load Fira Code from a CDN."""
    try:
        from rich._export_format import CONSOLE_SVG_FORMAT
    except ImportError:  # pragma: no cover - private module moved
        return None
    text = re.sub(r"\s*@font-face\s*\{\{.*?\}\}", "", CONSOLE_SVG_FORMAT, flags=re.DOTALL)
    return text.replace("font-family: Fira Code, monospace;", f"font-family: {_FONT_STACK};")


SVG_TEMPLATE = _svg_template()


def _option(opts: Any, name: str, default: Any = None) -> Any:
    return getattr(opts, name, default) if opts is not None else default


def modern_terminal() -> bool:
    """Windows Terminal, the VS Code terminal, ConEmu and ANSICON all process ANSI sequences, even
    when Rich's own probe of the console handle says "legacy" (it does for a redirected handle)."""
    env = os.environ
    return bool(
        env.get("WT_SESSION")
        or env.get("TERM_PROGRAM") == "vscode"
        or env.get("ConEmuANSI") == "ON"
        or env.get("ANSICON")
    )


def make_console(
    opts: Any = None,
    *,
    file: IO[str] | None = None,
    stderr: bool = False,
    width: int | None = None,
    record: bool = True,
    force_terminal: bool | None = None,
) -> Console:
    """Build the console for a command. `opts` is `caap.commands.common.GlobalOptions` (duck typed).

    * `--json`: human output goes to stderr, unstyled; stdout stays free for JSON lines.
    * `--ui plain`: no colour, ASCII glyphs and boxes.
    * `--no-color` / `NO_COLOR`: structure kept, colour dropped (Rich reads NO_COLOR itself).
    * not a terminal: no ANSI, no Live, no spinners.
    * non-UTF-8 stream or legacy Windows console: ASCII boxes and glyphs.
    """
    json_mode = bool(_option(opts, "json", False))
    plain_ui = str(_option(opts, "ui", "rich")).lower() == "plain"
    no_color = bool(_option(opts, "no_color", False))
    stream = file if file is not None else (sys.stderr if (stderr or json_mode) else sys.stdout)

    console = Console(
        file=stream,
        width=width,
        record=record,
        highlight=False,  # components colour things on purpose; no automatic number colouring
        emoji=False,  # ":smile:" in LLM text must stay as written
        force_terminal=force_terminal,
        no_color=True if no_color else None,
        color_system=None if (plain_ui or json_mode) else "auto",
        legacy_windows=False if modern_terminal() else None,
    )
    if not console.is_terminal:
        # Piped or captured output is not a legacy console, whatever Windows reports for the handle.
        console.legacy_windows = False
    encoding = (console.encoding or "utf-8").lower().replace("_", "-")
    ascii_mode = (
        plain_ui
        or json_mode
        or not encoding.startswith("utf")
        or bool(console.legacy_windows)
    )
    theme.use_ascii(ascii_mode)
    return console


def live_ok(console: Console) -> bool:
    """Spinners and Live panels only on a real terminal (CrewAI rule)."""
    return bool(console.is_terminal and not console.is_dumb_terminal and console.color_system)


def block_width(console: Console) -> int:
    """Width of top-level blocks: the terminal width, capped so wide screens stay readable."""
    return max(40, min(console.width, theme.WIDTH))


# --------------------------------------------------------------------------- recordings


def recorder(width: int | None = None) -> Console:
    """A silent, truecolor console that only records. Live frames never end up in a recording:
    committed blocks are replayed here instead."""
    import io

    return Console(
        file=io.StringIO(),
        width=width or theme.WIDTH,
        record=True,
        force_terminal=True,
        color_system="truecolor",
        legacy_windows=False,
        highlight=False,
        emoji=False,
    )


def export_svg(console: Console, title: str = "caap", *, clear: bool = False) -> str:
    kwargs: dict[str, Any] = {"title": title, "theme": TERMINAL_THEME, "clear": clear}
    if SVG_TEMPLATE:
        kwargs["code_format"] = SVG_TEMPLATE
        kwargs["font_aspect_ratio"] = 0.6
    return console.export_svg(**kwargs)


def save_recording(
    console: Console,
    svg: str | Path | None = None,
    html: str | Path | None = None,
    title: str = "caap",
) -> list[Path]:
    """Write terminal.svg and/or terminal.html from a recording console. Returns the paths."""
    written: list[Path] = []
    if svg:
        path = Path(svg)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(export_svg(console, title), encoding="utf-8", newline="\n")
        written.append(path)
    if html:
        path = Path(html)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            console.export_html(theme=TERMINAL_THEME, clear=False, inline_styles=True),
            encoding="utf-8",
            newline="\n",
        )
        written.append(path)
    return written
