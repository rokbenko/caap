"""Operator keys (`r` run, `y`/`n` verdict, `space` e-stop, `esc`).

The Live view must not repaint while a key is read, so `prompt_operator` publishes the
`OperatorPrompt`, pauses the Rich renderer (it prints the prompt panel and stops the Live view),
reads one key, and resumes the Live view afterwards. Without a Rich renderer (plain, JSON, tests)
it simply reads the key.

    key = prompt_operator(["r", "space"], "Reset the scene, then press [r] to run", bus=bus)
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable, Sequence
from typing import Any

from caap.events import OperatorPrompt

_NAMES = {" ": "space", "\r": "enter", "\n": "enter", "\x1b": "esc", "\t": "tab"}


def normalise(ch: str) -> str:
    """One raw character -> the key name used in `OperatorPrompt.keys`."""
    return _NAMES.get(ch, ch.lower())


def read_key(
    valid: Sequence[str] = (),
    *,
    timeout: float | None = None,
    poll: float = 0.02,
) -> str | None:
    """Block until one of `valid` is pressed (any key if empty). Nothing is echoed. Returns the key
    name, or None on timeout. Ctrl-C raises KeyboardInterrupt. Not a terminal: reads one line."""
    wanted = {normalise(k) if len(k) == 1 else k.lower() for k in valid}
    deadline = None if timeout is None else time.monotonic() + timeout
    if not sys.stdin or not sys.stdin.isatty():
        while True:
            line = sys.stdin.readline() if sys.stdin else ""
            if line == "":
                return None  # end of input
            body = line.rstrip("\r\n")
            key = normalise(body[:1]) if body else "enter"
            if not wanted or key in wanted:
                return key
    if sys.platform == "win32":
        import msvcrt

        while True:
            if msvcrt.kbhit():
                ch = msvcrt.getwch()
                if ch in ("\x00", "\xe0"):  # arrow and function keys send a second code
                    msvcrt.getwch()
                    continue
                if ch == "\x03":
                    raise KeyboardInterrupt
                key = normalise(ch)
                if not wanted or key in wanted:
                    return key
            elif deadline is not None and time.monotonic() >= deadline:
                return None
            else:
                time.sleep(poll)
    import select
    import termios
    import tty

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        while True:
            wait = poll if deadline is None else max(0.0, min(poll, deadline - time.monotonic()))
            if select.select([sys.stdin], [], [], wait)[0]:
                key = normalise(sys.stdin.read(1))
                if not wanted or key in wanted:
                    return key
            elif deadline is not None and time.monotonic() >= deadline:
                return None
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)


def prompt_operator(
    keys: Sequence[str],
    message: str,
    *,
    bus: Any = None,
    renderer: Any = None,
    timeout: float | None = None,
    read: Callable[..., str | None] = read_key,
) -> str | None:
    """Show the prompt, wait for one of `keys`, return it. Safe with every renderer."""
    if bus is not None:
        bus.publish(OperatorPrompt(keys=list(keys), message=message))
        bus.flush()  # the renderer has shown the prompt before the Live view is paused
    if renderer is None:
        from caap.ui.renderers import active_renderer

        renderer = active_renderer()
    pause = getattr(renderer, "pause", None)
    resume = getattr(renderer, "resume", None)
    if pause:
        pause()
    try:
        return read(list(keys), timeout=timeout)
    finally:
        if resume:
            resume()
