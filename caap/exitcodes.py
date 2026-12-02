"""Process exit codes."""

from enum import IntEnum


class Exit(IntEnum):
    OK = 0
    FAILED = 1  # the task or check failed (policy returned "failed:", doctor found a FAIL)
    USAGE = 2  # usage or config error, or a command that is not built yet
    SAFETY = 3  # e-stop, watchdog, or an unvalidated policy was refused
    LLM = 4  # LLM failure after the whole fallback chain
    HARDWARE = 5  # serial port or camera not found
    INTERRUPTED = 130  # Ctrl-C: the arm is held, then homed
