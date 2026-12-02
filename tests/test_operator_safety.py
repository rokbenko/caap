"""A command that moves the arm refuses to run without a terminal unless --yes opts in, before anything
connects; and the forward-kinematics TCP line the operator holds a ruler to. No hardware."""

from __future__ import annotations

import shutil

import pytest
from robot_fakes import START, Keys, make_backend, make_follower
from test_robot_cmds import ScriptedKeys, results
from typer.testing import CliRunner

from caap import paths
from caap.backend_real import save_pose
from caap.cli import app
from caap.commands import robot_cmds
from caap.exitcodes import Exit

runner = CliRunner()
REFUSAL = (
    "Refusing to move the arm: stdin is not a terminal and --yes was not passed. "
    "Only the operator runs this, from a terminal, with a hand on the e-stop."
)


class NoTerminal(ScriptedKeys):
    """Keys from a pipe: scripted, but stdin is not a console."""

    interactive = False


@pytest.fixture
def arm(monkeypatch, tmp_path):
    shutil.copytree(paths.config_dir(), tmp_path / "config")

    class Holder:
        pass

    h = Holder()
    h.cfg = tmp_path / "config"
    h.follower = make_follower()
    h.built = []
    h.keys = Keys()
    for name in ("home", "look", "bowl", "check"):
        save_pose(name, START, h.cfg)

    def factory(opts, out, *, speed_scale=None):
        backend, _, _, _ = make_backend(
            h.follower, config_dir=opts.config_dir, keys=h.keys, publish=out.event, speed_scale=speed_scale
        )
        h.built.append(backend)
        return backend

    monkeypatch.setattr(robot_cmds, "_make_backend", factory)
    h.keyboard = lambda cls, script=(): monkeypatch.setattr(robot_cmds, "_keyboard", lambda: cls(script))
    h.monkeypatch = monkeypatch
    yield h
    for backend in h.built:
        backend.close(rest=False)


def invoke(arm, *argv, json_out=False):
    args = ["--config-dir", str(arm.cfg)] + (["--json"] if json_out else []) + ["--ui", "plain", *argv]
    return runner.invoke(app, args)


MOVING = [
    ["robot", "home"],
    ["robot", "jog", "--joint", "shoulder_pan", "--delta", "3"],
    ["robot", "look"],
    ["robot", "teach", "--name", "look"],
    ["calib", "bg"],
    ["calib", "fixed"],
    ["calib", "spots"],
]


@pytest.mark.parametrize("argv", MOVING, ids=lambda a: " ".join(a))
def test_a_moving_command_refuses_without_a_terminal_and_before_anything_connects(arm, argv):
    arm.keyboard(NoTerminal)
    result = invoke(arm, *argv)
    assert result.exit_code == int(Exit.SAFETY) == 3, result.output
    assert REFUSAL in result.output.replace("\n", " ") or REFUSAL.split(". ")[0] in result.output
    assert not arm.built and not arm.follower.log, "nothing was built, nothing connected"


def test_the_refusal_text_is_exact(arm):
    arm.keyboard(NoTerminal)
    result = invoke(arm, "robot", "jog", "--joint", "shoulder_pan", "--delta", "3", json_out=True)
    assert result.exit_code == 3
    messages = [r["message"] for r in results(result.output) if r.get("type") == "Notice"]
    assert REFUSAL in messages


def test_the_real_keyboard_without_a_console_refuses_too(arm):
    """No monkeypatched keyboard: under the test runner stdin is not a terminal."""
    arm.monkeypatch.undo()  # the real _keyboard and the real _make_backend ...

    def never(*args, **kwargs):
        raise AssertionError("a backend must not even be built")

    arm.monkeypatch.setattr(robot_cmds, "_make_backend", never)
    result = invoke(arm, "robot", "home")
    assert result.exit_code == 3, result.output
    result2 = invoke(arm, "robot", "jog", "--joint", "shoulder_pan", "--delta", "3")
    assert result2.exit_code == 3


def test_yes_is_the_owners_explicit_opt_in(arm):
    arm.keyboard(NoTerminal)
    result = invoke(arm, "robot", "jog", "--joint", "shoulder_pan", "--delta", "3", "--yes")
    assert result.exit_code == 0, result.output
    assert arm.follower.sends(), "the arm moved"
    arm.follower.log.clear()
    assert invoke(arm, "robot", "home", "--yes").exit_code == 0
    looked = invoke(arm, "robot", "look", "--yes")  # no camera in this rig, and conftest.py lets nobody open a real one
    assert looked.exit_code == 5, looked.output


def test_the_interactive_commands_accept_yes_for_a_script(arm):
    arm.keyboard(NoTerminal, ["\n"])
    result = invoke(arm, "robot", "teach", "--name", "bowl", "--yes")
    assert result.exit_code == 0, result.output
    assert "Saved BOWL" in result.output


def test_read_only_status_needs_no_terminal(arm):
    arm.keyboard(NoTerminal)
    result = invoke(arm, "robot", "status")
    assert result.exit_code == 0, result.output
    assert "send_action" not in arm.follower.kinds()


def test_confirm_never_moves_silently_without_a_terminal():
    import typer

    class Say:
        def __init__(self):
            self.errors = []

        def error(self, text):
            self.errors.append(text)

    out = Say()
    with pytest.raises(typer.Exit) as exc:
        robot_cmds._confirm(out, NoTerminal([]), False, "The arm will move.")
    assert exc.value.exit_code == 3 and out.errors == [REFUSAL]
    robot_cmds._confirm(out, NoTerminal([]), True, "The arm will move.")  # --yes: fine


# ------------------------------------------------------------------------------------ the TCP line
TCP = "tcp x=21.3 y=4.1 z=1.6 cm (x forward, y left, z up of the base)"


def test_status_prints_the_tcp_in_centimetres(arm, monkeypatch):
    monkeypatch.setattr("caap.backend_real.tcp_pose", lambda joints: (0.213, 0.041, 0.016, 0.0))
    arm.keyboard(ScriptedKeys)
    result = invoke(arm, "robot", "status")
    assert result.exit_code == 0, result.output
    assert TCP in result.output
    final = results(invoke(arm, "robot", "status", json_out=True).output)[-1]
    assert final["tcp_cm"] == [21.3, 4.1, 1.6]


def test_status_without_kinematics_just_omits_the_line(arm, monkeypatch):
    monkeypatch.setattr("caap.backend_real.tcp_pose", lambda joints: None)
    arm.keyboard(ScriptedKeys)
    result = invoke(arm, "robot", "status")
    assert result.exit_code == 0 and "tcp x=" not in result.output
    assert results(invoke(arm, "robot", "status", json_out=True).output)[-1]["tcp_cm"] is None


def test_teach_prints_the_tcp_when_ready_on_p_and_on_save(arm, monkeypatch):
    values = iter([(0.10, 0.0, 0.05, 0.0), (0.20, 0.03, 0.02, 0.0), (0.30, -0.02, 0.01, 0.0)])
    monkeypatch.setattr("caap.backend_real.tcp_pose", lambda joints: next(values, (0.3, -0.02, 0.01, 0.0)))
    arm.keyboard(ScriptedKeys, ["p", "\n"])
    result = invoke(arm, "robot", "teach", "--name", "bowl")
    assert result.exit_code == 0, result.output
    lines = [line for line in result.output.splitlines() if line.startswith("tcp x=")]
    assert len(lines) >= 3, lines
    assert lines[0].startswith("tcp x=10.0 y=0.0 z=5.0 cm (x forward, y left, z up of the base)")
    assert any("x=20.0 y=3.0 z=2.0" in line for line in lines)
