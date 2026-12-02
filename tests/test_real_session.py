"""The session around the loop: operator keys typed ahead, the report after the last event, the
sandbox time limit from the config. No hardware, no network."""

import sys
import time
import types

import pytest
from test_orchestrator import POLICY, FakeSim, reply

from caap import run_session
from caap.commands.common import GlobalOptions
from caap.events import EventBus
from caap.gate import is_validated, mark_validated, policy_hash
from caap.llm import ScriptedLLM
from caap.run_session import Factories, RunArgs, execute_run


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CAAP_RUNS_DIR", str(tmp_path / "runs"))
    return tmp_path


# ------------------------------------------------------------------------------ operator keys
@pytest.fixture
def console(monkeypatch):
    """A fake Windows console: `typed` is its key buffer; reading a key takes the first wanted one."""
    typed: list[str] = []
    fake = types.SimpleNamespace(kbhit=lambda: bool(typed), getwch=lambda: typed.pop(0))
    monkeypatch.setitem(sys.modules, "msvcrt", fake)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(run_session, "_interactive", lambda: True)

    def read_key(valid=(), *, timeout=None, poll=0.02):
        while typed:
            key = typed.pop(0)
            if key in valid:
                return key
        return None  # nobody has pressed anything (the real one would keep waiting)

    monkeypatch.setattr("caap.ui.keys.read_key", read_key)
    return typed


def test_an_r_typed_before_the_prompt_never_starts_the_arm(console):
    ask = run_session._default_ask(EventBus([], threaded=False))
    console[:] = ["r", "y", "r"]  # a double tap, or typed while the model was still revising
    assert ask(["r", "q"], "press r to run") is None, "only a key pressed at the prompt counts"
    assert console == []
    console[:] = ["q"]
    assert run_session._drop_typed_ahead() == 1


def test_a_verdict_typed_early_still_counts(console):
    ask = run_session._default_ask(EventBus([], threaded=False))
    console[:] = ["y"]  # the operator saw the cube drop before the prompt came up: no motion at stake
    assert ask(["y", "n", "enter"], "did it work?") == "y"


def test_ctrl_c_in_the_key_buffer_is_not_swallowed(console):
    console[:] = ["x", "\x03"]
    with pytest.raises(KeyboardInterrupt):
        run_session._drop_typed_ahead()


def test_nothing_is_dropped_without_a_console(console, monkeypatch):
    monkeypatch.setattr(run_session, "_interactive", lambda: False)
    console[:] = ["r"]
    assert run_session._drop_typed_ahead() == 0 and console == ["r"]


# ---------------------------------------------------------------------------------- the report
def test_the_report_is_built_after_every_event_reached_events_jsonl(env, monkeypatch):
    class SlowRenderer:  # the Rich renderer saves terminal.svg on RunFinished, before the writer runs
        def __call__(self, event):
            if event.kind == "RunFinished":
                time.sleep(0.4)

        def close(self):
            pass

    seen = {}
    monkeypatch.setattr("caap.ui.renderers.make_renderer", lambda *a, **k: SlowRenderer())
    monkeypatch.setattr(
        run_session, "_write_report", lambda run_dir: seen.update(text=(run_dir / "events.jsonl").read_text("utf-8"))
    )
    code = execute_run(
        GlobalOptions(ui="plain", no_color=True),
        RunArgs(phases="correctness", sim_only=True),
        Factories(
            make_llm=lambda cfg, run_dir, bus: ScriptedLLM([reply(POLICY)]),
            make_sim=lambda cfg, run_dir, bus, speed: FakeSim([(10, 12.0)]),
            notes_path=env / "notes.md",
        ),
    )
    assert code == 0
    assert '"RunFinished"' in seen["text"], "the report must see the end of the run"


# ------------------------------------------------------------------------------------ the gate
def test_the_gate_hash_ignores_a_byte_order_mark_and_line_endings(env):
    assert policy_hash("﻿" + POLICY) == policy_hash(POLICY) == policy_hash(POLICY.replace("\n", "\r\n"))
    assert policy_hash(POLICY) != policy_hash(POLICY.replace("0.06", "0.07")), "any change of text is a new policy"
    assert policy_hash(POLICY) != policy_hash(POLICY + " "), "even a space"
    mark_validated(POLICY, success=9, total=10)
    assert is_validated("﻿" + POLICY.replace("\n", "\r\n"))
    mark_validated(POLICY, success=8, total=10)
    assert not is_validated(POLICY), "a later run below the threshold withdraws the validation"


# ------------------------------------------------------------------- nobody at the terminal
def test_real_refusal_needs_a_terminal_or_an_injected_operator(monkeypatch):
    monkeypatch.setattr(run_session, "_interactive", lambda: False)
    assert "stdin is not a terminal" in run_session.real_refusal(Factories())
    assert "hand on the e-stop" in run_session.real_refusal(Factories())
    assert run_session.real_refusal(Factories(ask=lambda bus: (lambda keys, message: "r"))) is None
    monkeypatch.setattr(run_session, "_interactive", lambda: True)
    assert run_session.real_refusal(Factories()) is None


# ------------------------------------------------------------------------------- the deadline
@pytest.mark.parametrize("deadline", ["2pm", "25:00", "14h"])
def test_a_deadline_that_cannot_be_read_is_a_usage_error_in_a_sim_run_too(env, deadline, capsys):
    code = execute_run(
        GlobalOptions(ui="plain", no_color=True),
        RunArgs(phases="correctness", sim_only=True, deadline=deadline),
        Factories(
            make_llm=lambda cfg, run_dir, bus: ScriptedLLM([reply(POLICY)]),
            make_sim=lambda cfg, run_dir, bus, speed: FakeSim([(10, 12.0)]),
            notes_path=env / "notes.md",
        ),
    )
    assert code == 2 and "Cannot start the run" in capsys.readouterr().out
    assert not (env / "runs").exists(), "nothing was started"
