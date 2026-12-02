"""Terminal UI for CaaP: one event stream in, a beautiful console out.

Library code never prints; it publishes events (`caap.events`). The renderers here subscribe:
`RichRenderer` (Live layout), `PlainRenderer` (`--ui plain`, non-TTY, NO_COLOR) and `JsonRenderer`
(`--json`). Colours, glyphs and widths live only in `caap.ui.theme`.

Imports are lazy so `caap --help` stays fast:

    from caap.ui import make_console, make_renderer
    from caap.ui import components, theme
"""

from __future__ import annotations

from typing import Any

_LAZY = {
    "make_console": ("caap.ui.console", "make_console"),
    "make_renderer": ("caap.ui.renderers", "make_renderer"),
    "RichRenderer": ("caap.ui.renderers", "RichRenderer"),
    "PlainRenderer": ("caap.ui.renderers", "PlainRenderer"),
    "JsonRenderer": ("caap.ui.renderers", "JsonRenderer"),
}

__all__ = [
    "JsonRenderer",
    "PlainRenderer",
    "RichRenderer",
    "components",
    "console",
    "fmt",
    "make_console",
    "make_renderer",
    "state",
    "theme",
]


def __getattr__(name: str) -> Any:
    if name in _LAZY:
        import importlib

        module, attr = _LAZY[name]
        return getattr(importlib.import_module(module), attr)
    if name in ("components", "console", "fmt", "state", "theme", "renderers", "help", "keys"):
        import importlib

        return importlib.import_module(f"caap.ui.{name}")
    raise AttributeError(f"module 'caap.ui' has no attribute {name!r}")
